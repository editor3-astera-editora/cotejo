"""Extração, alinhamento e triagem: o que o código decide sozinho, sem modelo."""
from cotejo.alinhamento import _blocos, alinhar
from cotejo.extracao import chave, extrair, frouxo
from cotejo.modelos import APLICADO, NAO_APLICADO, pdfs_do_livro
from cotejo.triagem import triar


def _cotejar(livro):
    pa, pb = pdfs_do_livro(livro)
    A, B = extrair(str(pa), True), extrair(str(pb))
    cs, als, info = alinhar(A, B)
    triar(cs)
    return A, B, cs, als, info


def test_extracao_agrupa_e_tipa_os_comentarios(livro):
    A, _, cs, _, _ = _cotejar(livro)
    assert A["paginas"] == 2
    assert [c.tipo for c in cs] == ["substituicao", "substituicao", "exclusao", "palavra", "realce", "realce"]
    assert cs[0].texto_marcado == "no Brasil" and cs[0].texto_inserir == "na regiao"
    assert sorted(cs[0].anotacoes) == ["Caret", "StrikeOut"]          # riscado + inserção = um comentário só
    assert cs[3].instrucao.startswith("Palavra: Enem")
    assert cs[5].pagina == 2 and cs[5].instrucao == "ajustar nomenclatura"
    assert all(c.autor == "Revisora" for c in cs)


def test_triagem_decide_por_codigo(livro):
    _, _, cs, _, _ = _cotejar(livro)
    assert [(c.status, c.origem) for c in cs] == [
        (APLICADO, "codigo"),         # substituição feita
        (NAO_APLICADO, "codigo"),     # substituição ignorada: trecho idêntico
        (APLICADO, "codigo"),         # parágrafo excluído
        (APLICADO, "codigo"),         # palavra marcada saiu
        (None, ""),                   # instrução aberta com trecho alterado: só o juiz decide
        (NAO_APLICADO, "codigo"),     # instrução aberta com trecho idêntico
    ]
    assert all(c.motivo for c in cs if c.status)


def test_alinhamento_localiza_o_trecho_no_pdf_corrigido(livro):
    _, _, cs, _, info = _cotejar(livro)
    assert cs[0].mudou and "⟦na regiao⟧" in cs[0].trecho_depois
    assert cs[1].mudou is False
    assert cs[4].mudou and "continua" in cs[4].trecho_depois
    assert all(c.pagina_nova == c.pagina and c.retangulos_novos for c in cs)
    assert info["paginas_identicas"] == 1                              # a página 2 não mudou


def test_alteracao_nao_solicitada(livro):
    _, _, _, als, _ = _cotejar(livro)
    assert [(a.antes, a.depois, a.pagina_nova) for a in als] == [("pequenas", "grandes", 1)]
    assert als[0].status == "nao_solicitada" and als[0].retangulos_novos


def test_sem_mudanca_nao_ha_falso_alarme(livro):
    pa, _ = pdfs_do_livro(livro)
    A = extrair(str(pa), True)
    cs, als, info = alinhar(A, extrair(str(pa)))
    triar(cs)
    assert als == [] and info["paginas_identicas"] == 2
    assert not any(c.mudou for c in cs)
    assert APLICADO not in {c.status for c in cs}                      # nada foi feito: nada pode sair aplicado


def test_hifenizacao_e_aspas_nao_sao_diferenca():
    assert frouxo("meto-\ndologias  ativas") == frouxo("metodologias ativas")
    assert chave("acre\u00additava") == "acreditava" and chave("“Brasil”") == '"Brasil"'
    ka = ["as", "meto-", "dologias", "ativas", "sao", "boas"]
    kb = ["as", "metodologias", "ativas", "sao", "otimas"]
    assert _blocos(ka, kb, [0, len(ka)], [0, len(kb)]) == [(5, 6, 4, 5)]
