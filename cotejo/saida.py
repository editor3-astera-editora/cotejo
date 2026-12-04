"""Saída do cotejo: o PDF final (cópia do B com os comentários restantes), ``vereditos.csv`` e ``relatorio.html``.

O PDF B original nunca é alterado: o final é um terceiro arquivo em ``resultado/``.
"""
from __future__ import annotations

import csv
import html
import math
import re
from collections import Counter
from pathlib import Path

import fitz

from .modelos import (APLICADO, INCERTO, NAO_APLICADO, NAO_SOLICITADA, ROTULO, Alteracao, Comentario, Resultado)

AUTOR = "Cotejo"
COR = {NAO_APLICADO: (1.0, 0.25, 0.25), INCERTO: (1.0, 0.72, 0.1), NAO_SOLICITADA: (0.3, 0.6, 1.0),
       APLICADO: (0.35, 0.8, 0.4)}
COR_HTML = {NAO_APLICADO: "#c92a2a", INCERTO: "#b7791f", NAO_SOLICITADA: "#1864ab", APLICADO: "#2b8a3e"}
CORTE = 600                     # máximo de caracteres de cada texto citado dentro de uma anotação
COLUNAS = ("id", "pagina", "pagina_nova", "tipo", "autor", "instrucao", "texto_marcado", "texto_inserir", "mudou",
           "status", "origem", "categoria", "motivo", "trecho_antes", "trecho_depois", "gabarito")


def _curto(s: str, n: int = CORTE) -> str:
    s = re.sub(r"\s+", " ", s or "").strip()
    return s if len(s) <= n else s[:n].rstrip() + "…"


SIMBOLO = {APLICADO: "✓", NAO_APLICADO: "✗", INCERTO: "?", NAO_SOLICITADA: "!"}
ETIQUETA = {APLICADO: "APLICADA", NAO_APLICADO: "NÃO APLICADA", INCERTO: "INCERTO", NAO_SOLICITADA: "NÃO SOLICITADA"}
ORDEM = (NAO_APLICADO, INCERTO, NAO_SOLICITADA, APLICADO)     # do que mais pede atenção para o que menos pede
OPACIDADE = {APLICADO: 0.28}                                  # o aplicado fica discreto; o pendente salta (0.5)


def texto_da_anotacao(x: Comentario | Alteracao) -> str:
    """O conteúdo do comentário que vai no PDF final: uma informação por linha, o veredito primeiro."""
    st = x.status or INCERTO
    L = [f"{SIMBOLO[st]} {ROTULO[st]}  ·  {x.id}"]
    if isinstance(x, Alteracao):
        L += [f"Antes: {_curto(x.antes) or '(nada)'}", f"Depois: {_curto(x.depois) or '(removido)'}"]
        if x.pagina:
            L.append(f"Página {x.pagina} do arquivo comentado")
    else:
        L.append(f"Pedido de {x.autor or 'revisor'} (pág. {x.pagina} do arquivo comentado): "
                 + (_curto(x.instrucao) or {"substituicao": "substituir o trecho riscado", "exclusao": "excluir o trecho",
                                            "insercao": "inserir texto"}.get(x.tipo, "(sem instrução)")))
        if x.texto_marcado and x.tipo in ("substituicao", "exclusao", "palavra"):
            L.append(f"Trecho marcado: “{_curto(x.texto_marcado, 200)}”")
        if x.texto_inserir:
            L.append(f"Texto pedido: “{_curto(x.texto_inserir)}”")
    if x.motivo:
        L.append(f"Conferência: {x.motivo}")
    return "\n".join(L)


def _etiqueta(page: fitz.Page, r: fitz.Rect | None, st: str, usados: list) -> None:
    """Etiqueta colorida na margem, na altura do trecho (ou no topo, sem trecho): o editor vê o veredito sem abrir
    o comentário. É desenhada na página (não é anotação) para não duplicar a lista de comentários do leitor."""
    txt = f"{SIMBOLO_ASCII[st]} {ETIQUETA[st]}"
    larg, alt = fitz.get_text_length(txt, "hebo", 5.5) + 7, 9.5
    pr = page.rect
    # sempre na margem, fora da mancha de texto da página (à esquerda; sem espaço, à direita)
    if not usados:             # a mancha é medida uma vez, antes da primeira etiqueta (que também é texto da página)
        tb = fitz.Rect(page.trimbox) & pr
        xs = [(w[0], w[2]) for w in page.get_text("words") if tb.x0 <= (w[0] + w[2]) / 2 <= tb.x1 and tb.y0 <= w[1] <= tb.y1]
        usados.append((min(a for a, _ in xs), max(b for _, b in xs)) if xs else (tb.x0 + 60, tb.x1 - 60))
    esq, dir_ = usados[0]
    x0 = esq - larg - 6 if esq - larg - 6 >= pr.x0 + 2 else min(dir_ + 6, pr.x1 - larg - 2)
    y0 = pr.y0 + 40 if r is None else r.y0 + max(0, (min(r.height, 14) - alt) / 2)
    q = fitz.Rect(x0, y0, x0 + larg, y0 + alt)
    while any(q.intersects(u) for u in usados[1:]) and q.y1 < pr.y1 - 4:     # duas na mesma linha: a segunda desce
        q += (0, alt + 1.5, 0, alt + 1.5)
    usados.append(q)
    cor = COR[st]
    page.draw_rect(q, color=None, fill=cor, radius=0.3, overlay=True)
    escuro = st == INCERTO
    page.insert_text((q.x0 + 3.5, q.y1 - 2.9), txt, fontname="hebo", fontsize=5.5,
                     color=(0.15, 0.1, 0) if escuro else (1, 1, 1), overlay=True)


SIMBOLO_ASCII = {APLICADO: "OK", NAO_APLICADO: "X", INCERTO: "?", NAO_SOLICITADA: "!"}   # a Helvetica não tem ✓ ✗


def _retangulos(page: fitz.Page, rs) -> list[fitz.Rect]:
    """Só os retângulos utilizáveis: números finitos, com área e dentro da página."""
    out = []
    for r in rs or []:
        try:
            v = [float(n) for n in r]
            if len(v) != 4 or not all(math.isfinite(n) for n in v):
                continue
            q = fitz.Rect(v).normalize() & page.rect
            if q.width >= 1 and q.height >= 1:
                out.append(q)
        except (TypeError, ValueError):
            continue
    return out


def _anotar(doc: fitz.Document, x: Comentario | Alteracao, pilha: Counter, etiquetas: dict) -> int:
    """Anota o item e devolve o índice (0-based) da página onde ele ficou."""
    pn = x.pagina_nova or x.pagina or 1
    page = doc[min(max(int(pn), 1), len(doc)) - 1]
    rs = _retangulos(page, x.retangulos_novos) if x.pagina_nova else []
    st = x.status or INCERTO
    cor = COR[st]
    an = None
    if rs:
        try:
            an = page.add_highlight_annot(quads=[r.quad for r in rs])
        except Exception:  # noqa: BLE001 - um retângulo ruim vira nota, não derruba a geração
            an = None
    if an is not None:
        an.set_colors(stroke=cor)
        try:                    # popup ao lado do realce, para leitores que só mostram o comentário por ele
            an.set_popup(fitz.Rect(rs[0].x1 + 8, rs[0].y0, rs[0].x1 + 268, rs[0].y0 + 150))
        except Exception:  # noqa: BLE001
            pass
        an.set_opacity(OPACIDADE.get(st, 0.5))
    else:                      # sem lugar no texto: nota no topo da página, uma abaixo da outra
        k = pilha[page.number]
        pilha[page.number] += 1
        r = page.rect
        col, lin = divmod(k, max(1, int((r.height - 40) // 24)))
        an = page.add_text_annot(fitz.Point(r.x0 + 12 + 24 * col, r.y0 + 12 + 24 * lin), "", icon="Comment")
        an.set_colors(stroke=cor)
    # autor e assunto com o veredito: a lista de comentários do Acrobat ordena e filtra por eles
    an.set_info(title=f"{AUTOR} · {ROTULO[st]}", content=texto_da_anotacao(x), subject=ROTULO[st])
    an.update()
    try:
        _etiqueta(page, rs[0] if rs else None, st, etiquetas.setdefault(page.number, []))
    except Exception:  # noqa: BLE001 - a etiqueta é enfeite: nunca derruba o comentário
        pass
    return page.number


def itens_do_pdf(res: Resultado, incluir_aplicados: bool = True) -> list:
    quais = {NAO_APLICADO, INCERTO, NAO_SOLICITADA} | ({APLICADO} if incluir_aplicados else set())
    # comentário ainda sem veredito (status None) é tratado como incerto: nunca some em silêncio
    return [x for x in [*res.comentarios, *res.alteracoes] if (x.status or INCERTO) in quais]


def _titulo(x) -> str:
    if isinstance(x, Alteracao):
        return f"{_curto(x.antes, 40) or '∅'} → {_curto(x.depois, 40) or '∅'}"
    return _curto(x.instrucao or x.texto_inserir or x.texto_marcado, 70) or x.tipo


def _resumo(doc: fitz.Document, res: Resultado, feitos: list) -> int:
    """Página de resumo no fim do PDF (não desloca a numeração): legenda das cores, contagens e como usar."""
    r0 = doc[0].rect
    pg = doc.new_page(-1, width=r0.width, height=r0.height)
    x, y = 60, 80
    pg.insert_text((x, y), "Cotejo: conferência das correções", fontname="hebo", fontsize=15)
    pg.insert_text((x, y + 18), _curto(res.livro, 80), fontname="helv", fontsize=10, color=(0.35, 0.35, 0.35))
    y += 52
    conta = Counter((i.status or INCERTO) for i, _ in feitos)
    explica = {NAO_APLICADO: "o pedido do revisor não foi atendido: corrigir",
               INCERTO: "não foi possível confirmar: conferir à mão",
               NAO_SOLICITADA: "o texto mudou sem que houvesse pedido: validar",
               APLICADO: "o pedido do revisor foi atendido"}
    for st in ORDEM:
        pg.draw_rect(fitz.Rect(x, y - 11, x + 16, y + 3), color=None, fill=COR[st])
        pg.insert_text((x + 26, y), f"{conta.get(st, 0):>3}   {ROTULO[st]}", fontname="hebo", fontsize=11)
        pg.insert_text((x + 26, y + 13), explica[st], fontname="helv", fontsize=9, color=(0.35, 0.35, 0.35))
        y += 38
    y += 8
    for linha in ("Cada trecho está realçado na cor do veredito, com uma etiqueta na margem.",
                  "Passe o mouse ou clique no realce para ver o pedido original e o motivo do veredito.",
                  "Os marcadores (painel lateral do leitor de PDF) levam direto a cada item, por veredito.",
                  "Na lista de comentários, ordene ou filtre por autor para separar os vereditos."):
        pg.insert_text((x, y), linha, fontname="helv", fontsize=9.5)
        y += 15
    return pg.number


def gerar_pdf(res: Resultado, destino: Path, incluir_aplicados: bool = True) -> int:
    doc = fitz.open(res.pdf_b)
    pilha: Counter = Counter()
    etiquetas: dict = {}
    feitos = []
    try:
        itens = itens_do_pdf(res, incluir_aplicados)
        # o aplicado primeiro: o realce pendente fica por cima quando os trechos se sobrepõem
        for x in sorted(itens, key=lambda i: (i.status or INCERTO) != APLICADO):
            try:
                feitos.append((x, _anotar(doc, x, pilha, etiquetas)))
            except Exception:  # noqa: BLE001 - o item problemático fica só no relatório
                continue
        # marcadores: um grupo por veredito, um item por comentário, na ordem das páginas
        toc = doc.get_toc(simple=True)
        try:
            pr = _resumo(doc, res, feitos)
            toc.append([1, "Cotejo: resumo e legenda", pr + 1])
        except Exception:  # noqa: BLE001
            pass
        for st in ORDEM:
            grupo = sorted(((p, x) for x, p in feitos if (x.status or INCERTO) == st), key=lambda t: (t[0], t[1].id))
            if grupo:
                toc.append([1, f"{SIMBOLO[st]} {ROTULO[st]} ({len(grupo)})", grupo[0][0] + 1])
                toc += [[2, f"p. {p + 1} · {x.id} · {_titulo(x)}", p + 1] for p, x in grupo]
        try:
            doc.set_toc(toc)
        except Exception:  # noqa: BLE001
            pass
        tmp = destino.with_suffix(".tmp.pdf")
        doc.save(tmp, deflate=True, garbage=0)
    finally:
        doc.close()
    tmp.replace(destino)
    return len(feitos)


def gerar_csv(res: Resultado, destino: Path) -> None:
    with open(destino, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh, delimiter=";")
        w.writerow(COLUNAS)
        for c in res.comentarios:
            w.writerow([c.id, c.pagina, c.pagina_nova or "", c.tipo, c.autor, c.instrucao, c.texto_marcado,
                        c.texto_inserir, "" if c.mudou is None else ("sim" if c.mudou else "não"), c.status or "",
                        c.origem, c.categoria, c.motivo, c.trecho_antes, c.trecho_depois, ""])
        for a in res.alteracoes:
            w.writerow([a.id, a.pagina or "", a.pagina_nova, "alteracao", "", "", a.antes, a.depois, "sim", a.status,
                        "codigo", "", a.motivo, a.antes, a.contexto or a.depois, ""])


# ---------------------------------------------------------------- relatório HTML
def _e(s) -> str:
    return html.escape("" if s is None else str(s))


def _trecho(s: str) -> str:
    """Escapa e destaca o que está entre ⟦ ⟧."""
    return re.sub(r"⟦(.*?)⟧", r"<mark>\1</mark>", _e(s), flags=re.S).replace("⟦", "").replace("⟧", "")


def _recortes(c: Comentario, dir_res: Path) -> str:
    out = ""
    for rot, rel in (("antes", c.recorte_antes), ("depois", c.recorte_depois)):
        if rel and (dir_res / rel).is_file():
            url = _e(rel.replace("\\", "/"))
            out += f'<a href="{url}" target="_blank"><img src="{url}" alt="{rot}" loading="lazy"></a>'
    return f'<div class="rec">{out}</div>' if out else ""


def _tabela_comentarios(cs: list[Comentario], dir_res: Path) -> str:
    L = ["<table><tr><th>id</th><th>pág. A → B</th><th>pedido</th><th>antes</th><th>depois</th><th>veredito</th></tr>"]
    for c in cs:
        pedido = f"<b>{_e(c.tipo)}</b> · {_e(c.autor)}<br>{_e(c.instrucao) or '<i>sem instrução</i>'}"
        if c.texto_inserir:
            pedido += f"<br><span class='ins'>inserir: {_e(c.texto_inserir)}</span>"
        L.append(f"<tr><td>{_e(c.id)}</td><td>{c.pagina} → {c.pagina_nova or '–'}</td><td>{pedido}</td>"
                 f"<td>{_trecho(c.trecho_antes or c.texto_marcado)}</td><td>{_trecho(c.trecho_depois)}"
                 f"{_recortes(c, dir_res)}</td><td>{_e(c.motivo)}<br><small>{_e(c.origem)}"
                 f"{' · ' + _e(c.categoria) if c.categoria else ''}</small></td></tr>")
    return "\n".join(L) + "</table>"


def _tabela_alteracoes(als: list[Alteracao]) -> str:
    L = ["<table><tr><th>id</th><th>pág. A → B</th><th>antes</th><th>depois</th><th>contexto</th></tr>"]
    for a in als:
        L.append(f"<tr><td>{_e(a.id)}</td><td>{a.pagina or '–'} → {a.pagina_nova}</td><td>{_e(a.antes)}</td>"
                 f"<td>{_e(a.depois)}</td><td>{_trecho(a.contexto)}"
                 f"{'<br><small>' + _e(a.motivo) + '</small>' if a.motivo else ''}</td></tr>")
    return "\n".join(L) + "</table>"


CSS = """
body{font-family:"Segoe UI",system-ui,sans-serif;color:#1e1e1e;margin:0;padding:24px 32px 60px;font-size:14px;line-height:1.45}
h1{font-size:22px;font-weight:600;margin:0 0 4px} h2{font-size:17px;font-weight:600;margin:28px 0 8px}
.sub{color:#666;margin-bottom:16px;overflow-wrap:anywhere}
.cartoes{display:flex;gap:12px;flex-wrap:wrap;margin:12px 0}
.cartao{border:1px solid #d5d5d5;border-radius:6px;padding:8px 14px;min-width:120px}
.cartao b{display:block;font-size:22px;font-weight:600}
table{border-collapse:collapse;width:100%;table-layout:fixed}
th,td{border:1px solid #ddd;padding:6px 8px;vertical-align:top;text-align:left;overflow-wrap:anywhere}
th{background:#f4f4f4;font-weight:600} th:first-child{width:56px} th:nth-child(2){width:84px}
mark{background:#fff3bf;padding:0 1px} .ins{color:#2b8a3e} small{color:#777}
.rec{display:flex;gap:6px;margin-top:6px} .rec img{max-width:100%;border:1px solid #ccc} .rec a{flex:1}
details{margin-top:24px} summary{cursor:pointer;font-size:17px;font-weight:600}
"""


def gerar_html(res: Resultado, destino: Path, dir_res: Path, pdf_final: Path | None = None) -> None:
    cs = res.comentarios
    por = {s: [c for c in cs if (c.status or INCERTO) == s] for s in (NAO_APLICADO, INCERTO, APLICADO)}
    origem = Counter(c.origem or "–" for c in cs)
    cart = "".join(f'<div class="cartao" style="border-left:5px solid {cor}"><b>{n}</b>{_e(rot)}</div>'
                   for rot, n, cor in (("aplicados", len(por[APLICADO]), COR_HTML[APLICADO]),
                                       ("não aplicados", len(por[NAO_APLICADO]), COR_HTML[NAO_APLICADO]),
                                       ("incertos", len(por[INCERTO]), COR_HTML[INCERTO]),
                                       ("alterações não solicitadas", len(res.alteracoes), COR_HTML[NAO_SOLICITADA])))
    P = [f"<!DOCTYPE html><html lang='pt-BR'><head><meta charset='utf-8'><title>Cotejo — {_e(res.livro)}</title>"
         f"<style>{CSS}</style></head><body><h1>Cotejo — {_e(res.livro)}</h1>",
         f"<div class='sub'>comentado: {_e(Path(res.pdf_a).name)} ({res.paginas_a} pág.) · corrigido: "
         f"{_e(Path(res.pdf_b).name)} ({res.paginas_b} pág.)"
         + (f" · PDF final: <a href='{_e(pdf_final.name)}'>{_e(pdf_final.name)}</a>" if pdf_final else "") + "</div>",
         f"<div class='cartoes'>{cart}</div>",
         f"<div class='sub'>{len(cs)} comentário(s): {origem.get('codigo', 0)} decidido(s) pelo código, "
         f"{origem.get('juiz', 0)} pelo juiz (modelo)"
         + (f", {origem['–']} sem veredito" if origem.get("–") else "")
         + f" · custo US$ {res.custo_usd:.2f} · {res.segundos:.0f} s</div>"]
    for s, tit in ((NAO_APLICADO, "Não aplicados"), (INCERTO, "Incertos (revisar)")):
        if por[s]:
            P.append(f"<h2 style='color:{COR_HTML[s]}'>{tit} — {len(por[s])}</h2>" + _tabela_comentarios(por[s], dir_res))
    if res.alteracoes:
        P.append(f"<h2 style='color:{COR_HTML[NAO_SOLICITADA]}'>Alterações não solicitadas — {len(res.alteracoes)}</h2>"
                 + _tabela_alteracoes(res.alteracoes))
    if not (por[NAO_APLICADO] or por[INCERTO] or res.alteracoes):
        P.append("<h2>Nenhuma pendência: todas as correções foram aplicadas.</h2>")
    if por[APLICADO]:
        P.append(f"<details><summary style='color:{COR_HTML[APLICADO]}'>Aplicados — {len(por[APLICADO])}</summary>"
                 + _tabela_comentarios(por[APLICADO], dir_res) + "</details>")
    P.append("</body></html>")
    destino.write_text("\n".join(P), encoding="utf-8")


def gerar(res: Resultado, dir_res: Path, *, incluir_aplicados: bool = True) -> dict:
    """Grava o PDF final, o CSV e o relatório em ``dir_res``; devolve os caminhos absolutos."""
    dir_res = Path(dir_res).resolve()
    dir_res.mkdir(parents=True, exist_ok=True)
    pdf = dir_res / f"{Path(res.pdf_b).stem}_cotejo.pdf"
    arq_csv, rel = dir_res / "vereditos.csv", dir_res / "relatorio.html"
    gerar_pdf(res, pdf, incluir_aplicados)
    gerar_csv(res, arq_csv)
    gerar_html(res, rel, dir_res, pdf)
    return {"pdf": str(pdf), "relatorio": str(rel), "csv": str(arq_csv)}
