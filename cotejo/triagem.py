"""Etapa 3 — triagem (só código): o veredito do que dá para decidir sem modelo. O que fica com ``status None``
vai ao juiz. Regra geral: o código só diz APLICADO com evidência literal; na dúvida, manda ao juiz.
"""
from __future__ import annotations

from .extracao import frouxo
from .modelos import APLICADO, INCERTO, NAO_APLICADO, Comentario


def _decidir(c: Comentario) -> tuple[str | None, str, str]:
    """(status, categoria, motivo)."""
    b, largo = frouxo(getattr(c, "_b", "")), frouxo(getattr(c, "_b_largo", ""))
    marcado, ins = frouxo(getattr(c, "texto_marcado_inteiro", c.texto_marcado)), frouxo(c.texto_inserir)
    if c.mudou is None:
        return None, "", ""
    if c.tipo == "substituicao":
        if not ins:
            return None, "", ""
        if not c.mudou:
            return NAO_APLICADO, "alteração de texto", "o trecho riscado continua idêntico no PDF corrigido"
        # o trecho correspondente no B é o texto pedido (com pouca sobra), e o riscado não ficou junto
        if ins in b and len(b) <= len(ins) * 1.15 + 12:
            return APLICADO, "alteração de texto", "o texto pedido está no lugar do trecho riscado"
        # o texto pedido está por perto (texto longo: até ~2 páginas, por causa do refluxo) e o riscado saiu
        achou = (len(ins) >= 25 and ins in largo) or (len(ins) >= 60 and ins in frouxo(getattr(c, "_b_regiao", "")))
        if achou and len(marcado) >= 15 and marcado not in largo and marcado not in ins:
            return APLICADO, "alteração de texto", "o texto pedido está no PDF corrigido e o trecho riscado saiu"
        return None, "alteração de texto", ""
    if c.tipo == "insercao":
        if not ins:
            return None, "", ""
        if (c.mudou and ins in b) or (len(ins) >= 25 and ins in largo):
            return APLICADO, "alteração de texto", "o texto pedido aparece no ponto indicado"
        if not c.mudou and not c._perto:
            return NAO_APLICADO, "alteração de texto", "nada mudou no ponto da inserção"
        return None, "alteração de texto", ""
    if c.tipo == "exclusao":
        # o texto da região saiu: não está no trecho correspondente nem a ~2 páginas dali
        sumiu = bool(marcado) and (len(b) <= max(2, 0.05 * len(marcado))
                                   or (len(marcado) >= 15 and marcado not in frouxo(getattr(c, "_b_regiao", ""))))
        if c.tem_imagem:
            ficou = getattr(c, "_figura_ficou", None)
            if ficou is False and (sumiu or not marcado):
                return APLICADO, "exclusão", "a figura e o texto da região marcada não aparecem mais no PDF corrigido"
            if ficou is True and marcado and not c.mudou:
                return NAO_APLICADO, "exclusão", "a figura e o texto da região marcada continuam no PDF corrigido"
            return None, "exclusão", ""
        if not marcado:
            return None, "exclusão", ""
        if not c.mudou:
            return NAO_APLICADO, "exclusão", "o trecho a excluir continua idêntico no PDF corrigido"
        if sumiu:
            return APLICADO, "exclusão", "o trecho marcado não existe mais no PDF corrigido"
        return None, "exclusão", ""
    if c.tipo == "palavra":
        p = frouxo(getattr(c, "_palavra", "")).casefold()
        if not c.mudou:
            return NAO_APLICADO, "alteração de texto", f"a palavra marcada ({c._palavra}) continua no trecho, inalterado"
        if p and p not in b.casefold():
            return APLICADO, "alteração de texto", f"a palavra marcada ({c._palavra}) saiu do trecho"
        return None, "alteração de texto", ""
    # realce e regiao: instrução livre
    if not c.instrucao:
        return INCERTO, "", ("o trecho mudou, mas o comentário não traz instrução" if c.mudou
                             else "comentário sem instrução e trecho inalterado: conferir o que o revisor queria")
    if c.tem_imagem:
        return None, "", ""
    if c.tipo == "realce" and not c.mudou and not c._perto:
        return NAO_APLICADO, "alteração de texto", "o trecho marcado e a vizinhança continuam idênticos no PDF corrigido"
    return None, "", ""


def triar(comentarios: list[Comentario]) -> None:
    for c in comentarios:
        st, cat, motivo = _decidir(c)
        c.categoria = cat
        if st is not None:
            c.status, c.origem, c.motivo = st, "codigo", motivo
