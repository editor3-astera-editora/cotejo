"""Etapa 2 — alinhamento (só código): diff por palavras do livro inteiro e, para cada comentário, o trecho
correspondente no PDF B (onde quer que o texto tenha ido parar com o refluxo).

O diff é do livro como uma sequência única: mudança de página ou de linha não aparece; só mudança de texto.
O que mudou sem que nenhum comentário aponte para lá vira ``Alteracao`` (não solicitada).
"""
from __future__ import annotations

import difflib
from collections import Counter
from pathlib import Path

import fitz

from .extracao import T_CHAVE, T_LIN, T_PAG, T_TXT, T_X0, T_X1, T_Y0, T_Y1, frouxo
from .modelos import Alteracao, Comentario

CONTEXTO = 30           # palavras de contexto de cada lado nos trechos que o juiz lê
TRECHO_MAX = 500        # palavras de um trecho marcado antes de cortar o miolo
VIZINHANCA = 40         # um realce inalterado com mudança a até N palavras ainda vai ao juiz
LONGE = 600             # texto longo pedido pelo revisor é procurado a até N palavras do ponto (≈ 2 páginas)
DPI = 110


def _txt(tokens, a, b, inteiro: bool = False) -> str:
    ts = [t[T_TXT].replace("­", "") for t in tokens[a:b]]
    if len(ts) > TRECHO_MAX and not inteiro:
        ts = ts[:TRECHO_MAX // 2] + ["[…]"] + ts[-TRECHO_MAX // 2:]
    return " ".join(ts)


def _trecho(tokens, a, b) -> str:
    return (_txt(tokens, max(0, a - CONTEXTO), a) + " ⟦" + _txt(tokens, a, b) + "⟧ "
            + _txt(tokens, b, min(len(tokens), b + CONTEXTO))).strip()


def _blocos(ka: list[str], kb: list[str], ia: list[int], ib: list[int]) -> list[tuple]:
    """Blocos diferentes ``(i1, i2, j1, j2)`` entre as duas sequências, sem os que só diferem na hifenização.

    As páginas idênticas (a maioria) são âncoras: o difflib, lento em sequência longa, só vê os trechos entre elas.
    """
    trechos, a0, b0 = [], 0, 0
    if len(ia) == len(ib):
        for p in range(len(ia) - 1):
            if ka[ia[p]:ia[p + 1]] == kb[ib[p]:ib[p + 1]]:
                if ia[p] > a0 or ib[p] > b0:
                    trechos.append((a0, ia[p], b0, ib[p]))
                a0, b0 = ia[p + 1], ib[p + 1]
    if len(ka) > a0 or len(kb) > b0:
        trechos.append((a0, len(ka), b0, len(kb)))
    brutos = []
    for a1, a2, b1, b2 in trechos:
        sm = difflib.SequenceMatcher(None, ka[a1:a2], kb[b1:b2], autojunk=False)
        brutos += [(i1 + a1, i2 + a1, j1 + b1, j2 + b1) for op, i1, i2, j1, j2 in sm.get_opcodes() if op != "equal"]
    out = []
    for i1, i2, j1, j2 in brutos:
        if frouxo("".join(ka[i1:i2])) == frouxo("".join(kb[j1:j2])):
            continue
        # apara as pontas iguais que o difflib às vezes deixa dentro do bloco
        while i1 < i2 and j1 < j2 and ka[i1] == kb[j1]:
            i1, j1 = i1 + 1, j1 + 1
        while i1 < i2 and j1 < j2 and ka[i2 - 1] == kb[j2 - 1]:
            i2, j2 = i2 - 1, j2 - 1
        out.append((i1, i2, j1, j2))
    return out


def _solto(x: str) -> bool:
    """Marcador de lista, número ou pontuação soltos: não é mudança de texto que valha um comentário."""
    return len(x) <= 3 and not any(ch.isalpha() for ch in x)


def _parecido(x: str, y: str) -> bool:
    sm = difflib.SequenceMatcher(None, x, y, autojunk=False)
    return sm.real_quick_ratio() >= 0.9 and sm.quick_ratio() >= 0.9 and sm.ratio() >= 0.9


def _miniatura(pg, bbox) -> bytes | None:
    """A área da página em 16×16 tons de cinza, com o brilho médio em 128: assinatura barata de uma figura."""
    r = fitz.Rect(bbox) & pg.rect
    if r.is_empty or r.width < 8 or r.height < 8:
        return None
    pm = pg.get_pixmap(matrix=fitz.Matrix(16 / r.width, 16 / r.height), clip=r, colorspace=fitz.csGRAY, alpha=False)
    px = pm.samples[:256]
    if len(px) < 200:
        return None
    media = sum(px) / len(px)
    return bytes(max(0, min(255, int(v - media + 128))) for v in px)


def figura_ficou(com: Comentario, da, db) -> bool | None:
    """A figura (imagem) sob a marcação ainda existe no B, a até 2 páginas dali? None = não há imagem para comparar
    (desenho vetorial, ou nenhuma figura na região)."""
    pa = da[com.pagina - 1]
    area = fitz.Rect(com.retangulo)
    alvos = [i["bbox"] for i in pa.get_image_info()
             if (fitz.Rect(i["bbox"]) & area).get_area() > 0.2 * min(fitz.Rect(i["bbox"]).get_area(), area.get_area() or 1)]
    minis = [(m, fitz.Rect(b)) for b in alvos if (m := _miniatura(pa, b))]
    if not minis:
        return None
    # distância medida nos dois exemplos: a mesma figura reexportada fica abaixo de ~25; figura removida, acima de 35
    pior = 0.0
    for m, ra in minis:
        menor = 255.0
        for q in range(max(0, com.pagina - 3), min(len(db), com.pagina + 2)):
            for i in db[q].get_image_info():
                rb = fitz.Rect(i["bbox"])
                if rb.height < 8 or abs(ra.width / ra.height - rb.width / rb.height) > 0.12 * (ra.width / ra.height):
                    continue
                mb = _miniatura(db[q], rb)
                if mb and len(mb) == len(m):
                    menor = min(menor, sum(abs(x - y) for x, y in zip(m, mb)) / len(m))
        pior = max(pior, menor)
    return True if pior < 22 else False if pior > 32 else None


def _retangulos(tokens, a, b) -> tuple[int | None, list[list[float]]]:
    """Página (1-based) e um retângulo por linha dos tokens [a, b), só da primeira página do trecho."""
    if a >= b:
        return None, []
    pag = tokens[a][T_PAG]
    linhas: dict[int, list[float]] = {}
    for t in tokens[a:b]:
        if t[T_PAG] != pag:
            break
        r = linhas.get(t[T_LIN])
        if r is None:
            linhas[t[T_LIN]] = [t[T_X0], t[T_Y0], t[T_X1], t[T_Y1]]
        else:
            r[0], r[1], r[2], r[3] = min(r[0], t[T_X0]), min(r[1], t[T_Y0]), max(r[2], t[T_X1]), max(r[3], t[T_Y1])
    return pag + 1, [[round(v, 1) for v in r] for r in linhas.values()]


def alinhar(A: dict, B: dict) -> tuple[list[Comentario], list[Alteracao], dict]:
    ta, tb = A["tokens"], B["tokens"]
    ka, kb = [t[T_CHAVE] for t in ta], [t[T_CHAVE] for t in tb]
    blocos = _blocos(ka, kb, A["ini_pag"], B["ini_pag"])
    na, nb = len(ta), len(tb)
    # posB[i]: posição no B do "vão" antes do token i do A
    posB = [0] * (na + 1)
    i = j = 0
    for i1, i2, j1, j2 in blocos:
        while i < i1:
            posB[i] = j
            i, j = i + 1, j + 1
        for k in range(i1, i2):
            posB[k] = j1
        i, j = i2, j2
    while i < na:
        posB[i] = j
        i, j = i + 1, j + 1
    posB[na] = nb

    usados = [False] * len(blocos)

    def tocados(a: int, b: int, folga: int = 0) -> list[int]:
        return [n for n, (i1, i2, _, _) in enumerate(blocos)
                if (i1 < b + folga and i2 > a - folga) or (i1 == i2 and a - folga <= i1 <= b + folga)]

    docs = None
    comentarios = []
    for n, c in enumerate(A["comentarios"], 1):
        com = Comentario(id=f"c{n:03d}", pagina=c["pagina"], tipo=c["tipo"], anotacoes=c["anotacoes"],
                         autor=c["autor"], instrucao=c["instrucao"], texto_inserir=c["texto_inserir"],
                         retangulo=[round(v, 1) for v in c["retangulo"]], tem_imagem=c["tem_imagem"])
        com._palavra = c.get("palavra", "")
        com._perto = False
        faixa = c["faixa"]
        if faixa is None:                   # sem texto na sequência (figura, cabeçalho): compara pela posição
            docs = docs or (fitz.open(A["pdf"]), fitz.open(B["pdf"]))
            _posicional(com, A, B, *docs)
            comentarios.append(com)
            continue
        a, b = faixa
        folga = 2 if a == b else 0          # a inserção é um ponto: o revisor nem sempre acerta o vão exato
        toc = tocados(a, b, folga)
        for k in toc:
            usados[k] = True
        for k in tocados(a, b, 2):          # a vizinhança imediata pertence ao comentário, não é "não solicitada"
            usados[k] = True
        a2 = min([a] + [blocos[k][0] for k in toc])
        b2 = max([b] + [blocos[k][1] for k in toc])
        j1 = min([posB[a2]] + [blocos[k][2] for k in toc])
        j2 = max([posB[b2]] + [blocos[k][3] for k in toc])
        com.mudou = bool(toc)
        com._perto = bool(toc) or bool(tocados(a, b, VIZINHANCA))
        com.texto_marcado = _txt(ta, a, b)
        com.trecho_antes = _trecho(ta, a2, b2)
        com.trecho_depois = _trecho(tb, j1, j2)
        com.texto_marcado_inteiro = _txt(ta, a, b, True)
        com._b = _txt(tb, j1, j2, True)                        # só o trecho correspondente, sem contexto
        com._b_largo = _txt(tb, max(0, j1 - 60), min(nb, j2 + 60), True)
        com._b_regiao = _txt(tb, max(0, j1 - LONGE), min(nb, j2 + LONGE), True)
        pag, rets = _retangulos(tb, j1, j2)
        if pag is None:                     # o trecho sumiu: aponta para a palavra vizinha
            k = min(max(j1 - 1, 0), nb - 1) if nb else None
            pag, rets = _retangulos(tb, k, k + 1) if k is not None else (None, [])
        com.pagina_nova, com.retangulos_novos = pag, rets
        if com.tem_imagem and com.tipo == "exclusao":
            docs = docs or (fitz.open(A["pdf"]), fitz.open(B["pdf"]))
            com._figura_ficou = figura_ficou(com, *docs)
        comentarios.append(com)

    # o que mudou e nenhum comentário reclama. Cada lado do bloco é anulado quando é só ruído: texto movido de
    # lugar (some aqui, reaparece igual ali), texto que um comentário pediu para entrar/sair, marcador de lista solto
    livres = [blocos[k] for k in range(len(blocos)) if not usados[k]]
    la = [frouxo("".join(ka[i1:i2])) for i1, i2, _, _ in livres]
    lb = [frouxo("".join(kb[j1:j2])) for _, _, j1, j2 in livres]
    pedidos_sair = [frouxo(getattr(c, "texto_marcado_inteiro", "")) for c in comentarios if c.tipo in ("substituicao", "exclusao")]
    pedidos_entrar = [frouxo(c.texto_inserir) for c in comentarios if c.texto_inserir]
    ok_a, ok_b = [True] * len(livres), [True] * len(livres)
    for n, x in enumerate(la):              # movido: some aqui e reaparece (quase) igual em outro bloco
        if not x:
            continue
        for m, y in enumerate(lb):
            if ok_b[m] and y and (x == y or (min(len(x), len(y)) >= 30 and _parecido(x, y))):
                ok_a[n] = ok_b[m] = False
                break
    for n, x in enumerate(la):
        if not x or _solto(x) or (len(x) >= 15 and any(x in p for p in pedidos_sair)):
            ok_a[n] = False
    for n, x in enumerate(lb):
        if not x or _solto(x) or (len(x) >= 15 and any(x in p for p in pedidos_entrar)):
            ok_b[n] = False
    grupos: list[list[int]] = []
    for n, (i1, i2, j1, j2) in enumerate(livres):
        if not ok_a[n] and not ok_b[n]:
            continue
        i1, i2 = (i1, i2) if ok_a[n] else (i2, i2)
        j1, j2 = (j1, j2) if ok_b[n] else (j2, j2)
        if grupos and i1 - grupos[-1][1] <= 4 and j1 - grupos[-1][3] <= 4:
            grupos[-1][1], grupos[-1][3] = i2, j2
        else:
            grupos.append([i1, i2, j1, j2])
    alteracoes = []
    for n, (i1, i2, j1, j2) in enumerate(grupos, 1):
        pag, rets = _retangulos(tb, j1, j2)
        if pag is None and nb:
            k = min(max(j1 - 1, 0), nb - 1)
            pag, rets = _retangulos(tb, k, k + 1)
        alteracoes.append(Alteracao(
            id=f"a{n:03d}", pagina=(ta[min(i1, na - 1)][T_PAG] + 1) if na else 0, pagina_nova=pag or 1,
            antes=_txt(ta, i1, i2), depois=_txt(tb, j1, j2), contexto=_trecho(tb, j1, j2), retangulos_novos=rets,
            motivo="texto alterado sem comentário correspondente"))
    ident = sum(1 for p in range(min(A["paginas"], B["paginas"]))
                if ka[A["ini_pag"][p]:A["ini_pag"][p + 1]] == kb[B["ini_pag"][p]:B["ini_pag"][p + 1]])
    return comentarios, alteracoes, {"paginas_identicas": ident, "blocos": len(blocos)}


def _ret_no_b(A: dict, B: dict, pag0: int, ret: list[float]) -> list[float]:
    """O mesmo retângulo na página do B: as áreas de corte coincidem, a sangria não."""
    ta, tb = A["trims"][pag0], B["trims"][min(pag0, B["paginas"] - 1)]
    dx, dy = tb[0] - ta[0], tb[1] - ta[1]
    return [round(ret[0] + dx, 1), round(ret[1] + dy, 1), round(ret[2] + dx, 1), round(ret[3] + dy, 1)]


def _posicional(com: Comentario, A: dict, B: dict, da, db) -> None:
    p0 = com.pagina - 1
    if p0 >= B["paginas"]:
        com.mudou, com._b, com._b_largo = None, "", ""
        return
    rb = _ret_no_b(A, B, p0, com.retangulo)
    antes = " ".join(da[p0].get_text("text", clip=fitz.Rect(com.retangulo)).split())
    depois = " ".join(db[p0].get_text("text", clip=fitz.Rect(rb)).split())
    com.texto_marcado = antes
    com.trecho_antes, com.trecho_depois = f"⟦{antes}⟧", f"⟦{depois}⟧"
    com.mudou = frouxo(antes) != frouxo(depois) if (antes or depois) else None
    com.pagina_nova, com.retangulos_novos = com.pagina, [rb]
    com._b = com._b_largo = depois
    com.tem_imagem = True


def recortar(comentarios: list[Comentario], A: dict, B: dict, dir_res: Path) -> None:
    """PNG antes/depois da região de cada comentário (para o juiz ver figura/ajuste visual e para o painel)."""
    if not comentarios:
        return
    pasta = dir_res / "recortes"
    pasta.mkdir(parents=True, exist_ok=True)
    da, db = fitz.open(A["pdf"]), fitz.open(B["pdf"])

    def salvar(doc, pag0, rets, nome) -> str:
        if pag0 is None or not 0 <= pag0 < len(doc) or not rets:
            return ""
        pg = doc[pag0]
        r = fitz.Rect(rets[0])
        for x in rets[1:]:
            r |= fitz.Rect(x)
        r = (r + (-45, -35, 45, 35)) & pg.rect
        if r.is_empty:
            return ""
        pg.get_pixmap(dpi=DPI, clip=r).save(pasta / nome)
        return f"recortes/{nome}"

    for c in comentarios:
        if not c.recorte_antes:
            c.recorte_antes = salvar(da, c.pagina - 1, [c.retangulo], f"{c.id}_antes.png")
        if not c.recorte_depois:
            rets = c.retangulos_novos
            if c.tem_imagem and c.pagina_nova == c.pagina:      # figura: a mesma área da página, não só o texto
                rets = rets + [_ret_no_b(A, B, c.pagina - 1, c.retangulo)]
            c.recorte_depois = salvar(db, (c.pagina_nova or c.pagina) - 1, rets, f"{c.id}_depois.png")
