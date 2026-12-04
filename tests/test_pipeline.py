"""O pipeline de ponta a ponta (sem gastar token: --sem-juiz ou juiz simulado), as saídas e o painel."""
import csv
import hashlib
import json
from collections import Counter

import fitz

from cotejo import juiz, painel
from cotejo.__main__ import main
from cotejo.coordenador import Opcoes, executar, livros_de
from cotejo.modelos import APLICADO, INCERTO, NAO_APLICADO, Resultado, dir_resultado, pdfs_do_livro, tem_resultado

from .conftest import criar_livro

SEM_JUIZ = Opcoes(sem_juiz=True)


def _sha(f):
    return hashlib.sha256(f.read_bytes()).hexdigest()


def test_resultado_vai_para_outputs_com_o_nome_do_livro(raiz, livro):
    antes = {f: _sha(f) for f in pdfs_do_livro(livro)}
    rs = executar(raiz / "Inputs", SEM_JUIZ, log=lambda *_: None)
    saida = raiz / "Outputs" / livro.name
    assert len(rs) == 1 and dir_resultado(livro) == saida and tem_resultado(livro)
    nomes = {f.name for f in saida.iterdir()}
    assert {"livro_corrigido_cotejo.pdf", "relatorio.html", "vereditos.csv", "cotejo.json", "estado.json"} <= nomes
    assert {f: _sha(f) for f in pdfs_do_livro(livro)} == antes          # os PDFs de entrada não são tocados
    assert sorted(p.name for p in livro.iterdir()) == ["correcao_aplicada", "cotejo"]   # nada gravado em Inputs


def test_pdf_final_marca_os_quatro_vereditos(raiz, livro):
    executar(raiz / "Inputs", SEM_JUIZ, log=lambda *_: None)
    doc = fitz.open(dir_resultado(livro) / "livro_corrigido_cotejo.pdf")
    anots = [a for p in doc for a in p.annots()]
    assert Counter(a.info["subject"] for a in anots) == {
        "CORREÇÃO APLICADA": 3, "NÃO APLICADO": 2, "INCERTO": 1, "ALTERAÇÃO NÃO SOLICITADA": 1}
    assert all(a.info["title"].startswith("Cotejo") and a.info["content"] for a in anots)
    assert not any("conferido por" in a.info["content"] for a in anots)
    assert len(doc) == 3                                               # as 2 páginas do livro + o resumo no fim
    grupos = [t[1] for t in doc.get_toc() if t[0] == 1]
    assert any("NÃO APLICADO (2)" in g for g in grupos) and any("CORREÇÃO APLICADA (3)" in g for g in grupos)


def test_sem_aplicados_traz_so_as_pendencias(raiz, livro):
    executar(raiz / "Inputs", Opcoes(sem_juiz=True, incluir_aplicados=False), log=lambda *_: None)
    doc = fitz.open(dir_resultado(livro) / "livro_corrigido_cotejo.pdf")
    assert "CORREÇÃO APLICADA" not in {a.info["subject"] for p in doc for a in p.annots()}


def test_csv_e_json(raiz, livro):
    executar(raiz / "Inputs", SEM_JUIZ, log=lambda *_: None)
    d = dir_resultado(livro)
    with open(d / "vereditos.csv", encoding="utf-8-sig", newline="") as fh:
        linhas = list(csv.DictReader(fh, delimiter=";"))
    assert len(linhas) == 7 and "gabarito" in linhas[0] and all(not x["gabarito"] for x in linhas)
    res = Resultado.ler(d / "cotejo.json")
    assert [c.status for c in res.comentarios] == [APLICADO, NAO_APLICADO, APLICADO, APLICADO, INCERTO, NAO_APLICADO]
    assert len(res.alteracoes) == 1 and res.custo_usd == 0
    assert "relatorio" in (d / "relatorio.html").read_text(encoding="utf-8").lower() or (d / "relatorio.html").stat().st_size > 500


def test_livro_com_resultado_e_ignorado(raiz, livro):
    logs = []
    executar(raiz / "Inputs", SEM_JUIZ, log=logs.append)
    pdf = dir_resultado(livro) / "livro_corrigido_cotejo.pdf"
    marca = pdf.stat().st_mtime_ns
    novo = criar_livro(raiz / "Inputs", "Outro livro")
    logs.clear()
    rs = executar(raiz / "Inputs", SEM_JUIZ, log=logs.append)
    assert [r.livro for r in rs] == ["Outro livro"] and tem_resultado(novo)      # só o livro novo foi feito
    assert pdf.stat().st_mtime_ns == marca
    assert any("ignorado" in m and livro.name in m for m in logs)
    assert executar(raiz / "Inputs", SEM_JUIZ, log=lambda *_: None) == []        # tudo pronto: nada a fazer
    rs = executar(raiz / "Inputs", Opcoes(sem_juiz=True, forcar=True), log=lambda *_: None)
    assert len(rs) == 2 and pdf.stat().st_mtime_ns != marca                      # --forcar refaz


def test_pasta_sem_livros_e_livro_incompleto(raiz, livro):
    assert executar(raiz / "Outputs" if (raiz / "Outputs").exists() else raiz, SEM_JUIZ, log=lambda *_: None) is None
    (raiz / "Inputs" / "Incompleto" / "cotejo").mkdir(parents=True)             # sem correcao_aplicada: não é livro
    assert [p.name for p in livros_de(raiz / "Inputs")] == [livro.name]
    extra = livro / "cotejo" / "segundo.pdf"
    extra.write_bytes(pdfs_do_livro(livro)[0].read_bytes())                     # dois PDFs na pasta: erro claro, sem saída
    logs = []
    assert executar(raiz / "Inputs", SEM_JUIZ, log=logs.append) == []
    assert any("esperava 1 PDF" in m for m in logs) and not tem_resultado(livro)


def test_juiz_simulado_decide_o_residuo(raiz, livro, monkeypatch):
    vistos = []

    def falso(itens, dir_res, modelo, esforco, imagem):
        vistos.extend(i["id"] for i in itens)
        return ({i["id"]: {"id": i["id"], "status": "aplicado", "categoria": "alteração de texto",
                           "motivo": "a troca atende ao pedido"} for i in itens}, 0.0123, "")

    monkeypatch.setattr(juiz, "_chamar", falso)
    rs = executar(raiz / "Inputs", Opcoes(), log=lambda *_: None)
    c = rs[0].comentarios[4]
    assert vistos == ["c005"]                                          # só o resíduo vai ao modelo
    assert (c.status, c.origem, c.motivo) == (APLICADO, "juiz", "a troca atende ao pedido")
    assert rs[0].custo_usd == 0.0123
    est = json.loads((dir_resultado(livro) / "estado.json").read_text(encoding="utf-8"))
    assert est["situacao"] == "concluido" and est["contagens"]["julgados"] == 1 and est["contagens"]["por_codigo"] == 5


def test_juiz_que_falha_vira_incerto(raiz, livro, monkeypatch):
    monkeypatch.setattr(juiz, "_chamar", lambda *a, **k: ({}, 0.0, "tempo esgotado"))
    rs = executar(raiz / "Inputs", Opcoes(), log=lambda *_: None)
    c = rs[0].comentarios[4]
    assert c.status == INCERTO and "juiz falhou" in c.motivo
    assert not any(x.status is None for x in rs[0].comentarios)


def test_cli_e_painel(raiz, livro, capsys):
    assert main(["executar", str(raiz / "Inputs"), "--sem-juiz"]) == 0
    assert "1 livro(s) cotejado(s)" in capsys.readouterr().out
    assert main([str(raiz / "Inputs"), "--sem-juiz"]) == 0             # sem o comando: executar é o padrão
    assert "ignorado" in capsys.readouterr().out
    assert main(["status", str(raiz / "Inputs")]) == 0
    assert "concluido" in capsys.readouterr().out
    assert main(["executar", str(raiz / "nao-existe")]) == 2
    e = painel.estado(raiz / "Inputs")
    x = e["livros"][0]
    assert x["situacao"] == "concluido" and x["saidas"]["pdf"].startswith("/arquivo?")
    assert [t["situacao"] for t in x["trilha"]] == ["feita"] * 5
    assert painel.arquivo(raiz / "Inputs", livro.name, "vereditos.csv") is not None
    assert painel.arquivo(raiz / "Inputs", livro.name, "../../Inputs/" + livro.name + "/cotejo/livro_comentado.pdf") is None
    assert painel.arquivo(raiz / "Inputs", livro.name, "estado.json") is None
