"""Etapa 1 — extração (só código): o texto dos dois PDFs como uma sequência de palavras e os comentários do PDF A.

``extrair(pdf)`` roda num processo por PDF (o PyMuPDF não é seguro entre threads) e devolve só tipos simples.
O texto vem recortado pela área de corte (TrimBox): a sangria traz data/hora de exportação em toda página.
Cabeçalho, rodapé e fólio saem da sequência (senão todo refluxo de texto viraria diferença), mas ficam em
``extras`` para o comentário que aponte para eles.
"""
from __future__ import annotations

import re
import unicodedata
from collections import Counter, defaultdict

import fitz

SOFT = "­"
_TRAD = str.maketrans({"“": '"', "”": '"', "‘": "'", "’": "'", "–": "-", "—": "-", " ": " "})
MARCACAO = ("Highlight", "Underline", "Squiggly", "StrikeOut")
IGNORAR = ("Popup", "Link", "Widget")
RE_PALAVRA = re.compile(r"^\s*Palavra:\s*(.+?)\s*\|\s*P[aá]gina", re.I)
RE_EXCLUIR = re.compile(r"^\s*(excluir|exclua|deletar|remover|retirar|suprimir|apagar|cortar)\b", re.I)
RE_VISUAL = re.compile(r"negrito|it[aá]lico|\bcor(es)?\b|espa[cç]|alinh|recuo|imagem|imagens|figura|ilustra|"
                       r"\bfoto|gr[aá]fico|quebra|[oó]rf[ãa]|vi[uú]va|centraliz|tamanho|margem|diagrama|tabela|"
                       r"[ií]cone|traduz|caixa alta|mai[uú]scul|min[uú]scul|sublinh|\bbox\b|quadro", re.I)

# token da sequência: (texto, chave, pagina0, x0, y0, x1, y1, linha)
T_TXT, T_CHAVE, T_PAG, T_X0, T_Y0, T_X1, T_Y1, T_LIN = range(8)


def chave(t: str) -> str:
    """Forma de comparação de uma palavra: sem hífen invisível, aspas e travessões unificados."""
    return unicodedata.normalize("NFKC", t.replace(SOFT, "")).translate(_TRAD)


def frouxo(s: str) -> str:
    """Texto sem espaços nem hifens: iguala hifenizações e quebras de linha diferentes."""
    return re.sub(r"[\s\-]+", "", chave(s))


def _linhas(palavras):
    ls = defaultdict(list)
    for w in palavras:
        ls[(w[5], w[6])].append(w)
    return ls


def extrair(pdf: str, com_anotacoes: bool = False) -> dict:
    doc = fitz.open(pdf)
    por_pag, trims = [], []
    for p in doc:
        tb = fitz.Rect(p.trimbox) & p.rect
        if tb.is_empty or tb.width < 50:
            tb = p.rect
        trims.append([tb.x0, tb.y0, tb.x1, tb.y1])
        m = tb + (-1, -1, 1, 1)
        por_pag.append([w for w in p.get_text("words") if m.contains(fitz.Point((w[0] + w[2]) / 2, (w[1] + w[3]) / 2))])

    # cabeçalho/rodapé/fólio: a mesma linha (dígitos à parte), na mesma altura, na faixa de cima ou de baixo, em 3+ páginas
    def assinatura(i, ws):
        tb = trims[i]
        y = min(w[1] for w in ws) - tb[1]
        alt = tb[3] - tb[1]
        if 0.13 * alt < y < 0.87 * alt:
            return None
        return round(y / 3), re.sub(r"\d+", "#", " ".join(w[4] for w in ws))

    conta = Counter()
    for i, ws in enumerate(por_pag):
        for a in {assinatura(i, l) for l in _linhas(ws).values()} - {None}:
            conta[a] += 1
    tokens, extras, ini_pag, n_lin = [], defaultdict(list), [], 0
    for i, ws in enumerate(por_pag):
        ini_pag.append(len(tokens))
        fora = {k for k, l in _linhas(ws).items() if conta.get(assinatura(i, l), 0) >= 3}
        ant, pend = None, None
        for w in ws:
            k = (w[5], w[6])
            if k in fora:
                extras[i].append((w[4], w[0], w[1], w[2], w[3]))
                continue
            if k != ant:
                n_lin += 1
                ant = k
            if pend is not None:            # a palavra anterior terminou em hífen invisível: é a mesma palavra
                t = pend[T_TXT] + w[4]
                tokens[-1] = (t, chave(t), *pend[2:])
                pend = tokens[-1] if w[4].endswith(SOFT) else None
                continue
            tokens.append((w[4], chave(w[4]), i, w[0], w[1], w[2], w[3], n_lin))
            if w[4].endswith(SOFT):
                pend = tokens[-1]
    ini_pag.append(len(tokens))
    out = {"pdf": pdf, "paginas": len(doc), "tokens": tokens, "ini_pag": ini_pag, "trims": trims,
           "extras": dict(extras), "comentarios": []}
    if com_anotacoes:
        out["comentarios"] = _comentarios(doc, tokens, ini_pag)
    return out


def _dentro(tokens, a, b, rets) -> list[int]:
    """Índices dos tokens [a, b) cujo centro cai em algum dos retângulos."""
    out = []
    for i in range(a, b):
        t = tokens[i]
        cx, cy = (t[T_X0] + t[T_X1]) / 2, (t[T_Y0] + t[T_Y1]) / 2
        if any(r[0] <= cx <= r[2] and r[1] <= cy <= r[3] for r in rets):
            out.append(i)
    return out


def _faixa(idx: list[int]) -> tuple[int, int] | None:
    """O maior grupo contíguo dos índices (um salto de mais de 8 palavras separa grupos)."""
    if not idx:
        return None
    grupos, g = [], [idx[0]]
    for i in idx[1:]:
        if i - g[-1] > 8:
            grupos.append(g)
            g = []
        g.append(i)
    grupos.append(g)
    g = max(grupos, key=len)
    return g[0], g[-1] + 1


def _mais_perto(tokens, a, b, x, y) -> int | None:
    melhor, dmin = None, 1e9
    for i in range(a, b):
        t = tokens[i]
        dx = max(t[T_X0] - x, 0, x - t[T_X1])
        dy = max(t[T_Y0] - y, 0, y - t[T_Y1])
        d = dx + 4 * dy                     # a linha pesa mais do que a coluna
        if d < dmin:
            melhor, dmin = i, d
    return melhor if dmin < 120 else None


def _comentarios(doc, tokens, ini_pag) -> list[dict]:
    out = []
    for p in doc:
        anots = {}
        for an in p.annots() or []:
            tipo = an.type[1]
            if tipo in IGNORAR:
                continue
            r = an.rect
            quads = []
            v = an.vertices or []
            if tipo in MARCACAO and v and len(v) % 4 == 0 and not isinstance(v[0], list):
                for q in range(0, len(v), 4):
                    xs, ys = [pt[0] for pt in v[q:q + 4]], [pt[1] for pt in v[q:q + 4]]
                    quads.append([min(xs), min(ys), max(xs), max(ys)])
            anots[an.xref] = {"xref": an.xref, "tipo": tipo, "texto": (an.info.get("content") or "").strip(),
                              "autor": an.info.get("title") or "", "ret": [r.x0, r.y0, r.x1, r.y1], "quads": quads,
                              "irt": an.irt_xref or 0}
        if not anots:
            continue

        def raiz(x):
            visto = set()
            while anots[x]["irt"] and anots[x]["irt"] in anots and x not in visto:
                visto.add(x)
                x = anots[x]["irt"]
            return x

        grupos = defaultdict(list)
        for x in anots:
            grupos[raiz(x)].append(anots[x])
        imgs = [i["bbox"] for i in p.get_image_info()]
        a, b = ini_pag[p.number], ini_pag[p.number + 1]
        for g in grupos.values():
            g.sort(key=lambda m: (m["ret"][1], m["ret"][0]))
            tipos = [m["tipo"] for m in g]
            marc = [m for m in g if m["tipo"] in MARCACAO]
            caret = next((m for m in g if m["tipo"] == "Caret"), None)
            regiao = [m for m in g if m["tipo"] not in MARCACAO and m["tipo"] not in ("Caret", "Text")]
            notas = " / ".join(dict.fromkeys(m["texto"] for m in g if m["texto"] and m is not caret))
            ret = [min(m["ret"][0] for m in g), min(m["ret"][1] for m in g),
                   max(m["ret"][2] for m in g), max(m["ret"][3] for m in g)]
            c = {"pagina": p.number + 1, "anotacoes": tipos, "autor": g[0]["autor"], "instrucao": notas,
                 "texto_inserir": "", "retangulo": ret, "faixa": None, "tem_imagem": False}
            rets = [q for m in marc for q in (m["quads"] or [m["ret"]])] or [m["ret"] for m in regiao]
            faixa = _faixa(_dentro(tokens, a, b, rets)) if rets else None
            if caret is not None:
                c["texto_inserir"] = caret["texto"]
                c["tipo"] = "substituicao" if marc else "insercao"
                if faixa is None:
                    cx, cy = (caret["ret"][0] + caret["ret"][2]) / 2, (caret["ret"][1] + caret["ret"][3]) / 2
                    i = _mais_perto(tokens, a, b, cx, cy)
                    if i is not None:
                        i += cx > (tokens[i][T_X0] + tokens[i][T_X1]) / 2
                        faixa = (i, i)
            elif marc:
                m = RE_PALAVRA.match(notas)
                if m:
                    c["tipo"], c["palavra"] = "palavra", m.group(1)
                elif "StrikeOut" in tipos and not notas:
                    c["tipo"] = "exclusao"
                else:
                    c["tipo"] = "realce"
            else:
                c["tipo"] = "exclusao" if RE_EXCLUIR.match(notas) else "regiao"
                if faixa is None and not regiao:          # nota adesiva: vale a linha mais próxima do ícone
                    i = _mais_perto(tokens, a, b, ret[0], (ret[1] + ret[3]) / 2)
                    if i is not None:
                        lin = tokens[i][T_LIN]
                        ids = [k for k in range(a, b) if tokens[k][T_LIN] == lin]
                        faixa = (ids[0], ids[-1] + 1)
                area = fitz.Rect(ret)
                c["tem_imagem"] = any((fitz.Rect(i) & area).get_area() > 0.2 * min(fitz.Rect(i).get_area(), area.get_area() or 1)
                                      for i in imgs)
            c["faixa"] = faixa
            if faixa is None or RE_VISUAL.search(notas):
                c["tem_imagem"] = True
            out.append(c)
    return out
