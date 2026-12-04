"""Fábrica de um livro sintético (dois PDFs pequenos feitos com o PyMuPDF): nenhum conteúdo real de livro no repositório.

O PDF A traz um comentário de cada tipo; o PDF B aplica uns, ignora outros e muda um trecho que ninguém pediu.
"""
from __future__ import annotations

import sys
from pathlib import Path

import fitz
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

ENCHIMENTO = ("Este texto de enchimento separa os trechos comentados para que uma mudanca nao fique na vizinhanca "
              "da outra. Ele se repete igual nos dois arquivos e por isso nunca aparece como diferenca. " * 2)

# (texto no A, texto no B); None no B = parágrafo removido
PAG1 = [
    ("A escola no Brasil mudou muito nas ultimas decadas.", "A escola na regiao mudou muito nas ultimas decadas."),
    ("O professor transmite o conhecimento em aulas expositivas longas.",) * 2,
    ("Este paragrafo inteiro deve ser excluido do livro agora.", None),
    ("O Enem avalia os estudantes do pais todos os anos.", "O exame avalia os estudantes do pais todos os anos."),
    ("As turmas sao pequenas e bem organizadas dentro da escola.", "As turmas sao grandes e bem organizadas dentro da escola."),
    ("A avaliacao formativa acompanha todo o processo.", "A avaliacao continua acompanha todo o processo."),
]
PAG2 = [(ENCHIMENTO,) * 2, ("Ensino Fundamental 2 e Ensino Medio.",) * 2, (ENCHIMENTO,) * 2]


def _pdf(destino: Path, paginas: list[list[str | None]]) -> fitz.Document:
    doc = fitz.open()
    for linhas in paginas:
        pg = doc.new_page(width=420, height=600)
        y = 110.0
        for t in linhas:
            if t is None:
                continue
            y += pg.insert_textbox(fitz.Rect(50, y, 370, 590), t, fontname="helv", fontsize=10) * 0 + 14 * (1 + len(t) // 62) + 10
    return doc


def _marcar(pg, fn, trecho: str, nota: str = ""):
    an = fn(quads=pg.search_for(trecho, quads=True))
    an.set_info(title="Revisora", content=nota)
    an.update()
    return an


def _substituir(pg, riscar: str, inserir: str) -> None:
    """Como o Acrobat grava "substituir texto": uma inserção (Caret) e o riscado em resposta a ela."""
    r = pg.search_for(riscar)[0]
    caret = pg.add_caret_annot(fitz.Point(r.x1, r.y1))
    caret.set_info(title="Revisora", content=inserir)
    caret.update()
    risco = _marcar(pg, pg.add_strikeout_annot, riscar)
    risco.set_irt_xref(caret.xref)
    risco.update()


def criar_livro(inputs: Path, nome: str = "Livro teste") -> Path:
    livro = inputs / nome
    (livro / "cotejo").mkdir(parents=True)
    (livro / "correcao_aplicada").mkdir()
    a = _pdf(livro, [[x[0] for x in PAG1], [x[0] for x in PAG2]])
    p1, p2 = a[0], a[1]
    _substituir(p1, "no Brasil", "na regiao")                                   # c001: aplicada
    _substituir(p1, "aulas expositivas longas", "atividades praticas")          # c002: não aplicada
    _marcar(p1, p1.add_strikeout_annot, PAG1[2][0])                             # c003: exclusão aplicada
    _marcar(p1, p1.add_highlight_annot, "Enem", "Palavra: Enem | Página: 1")    # c004: palavra saiu
    _marcar(p1, p1.add_highlight_annot, PAG1[5][0], "ajustar para realidade local")   # c005: mudou → juiz
    _marcar(p2, p2.add_highlight_annot, PAG2[1][0], "ajustar nomenclatura")     # c006: inalterado → não aplicada
    a.save(livro / "cotejo" / "livro_comentado.pdf")
    b = _pdf(livro, [[x[1] for x in PAG1], [x[1] for x in PAG2]])
    b.save(livro / "correcao_aplicada" / "livro_corrigido.pdf")
    return livro


@pytest.fixture
def raiz(tmp_path: Path) -> Path:
    (tmp_path / "Inputs").mkdir()
    return tmp_path


@pytest.fixture
def livro(raiz: Path) -> Path:
    return criar_livro(raiz / "Inputs")
