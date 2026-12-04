"""Contrato de dados do cotejo: o que cada etapa lê e grava.

Layout::

    Inputs/<livro>/cotejo/*.pdf               PDF A: com os comentários do revisor
    Inputs/<livro>/correcao_aplicada/*.pdf    PDF B: com as correções aplicadas, sem comentários
    Outputs/<livro>/                   tudo o que o pipeline grava (apagar a pasta faz o livro ser refeito)
        estado.json                    progresso, lido pelo painel (estado.py)
        cotejo.json                    comentários + alterações com o veredito (Resultado)
        recortes/<id>_antes.png|_depois.png   só dos itens que vão ao juiz com imagem ou ficam pendentes
        <nome do PDF B>_cotejo.pdf     PDF final: o B com os comentários restantes
        relatorio.html, vereditos.csv

Páginas são sempre 1-based. Retângulos são ``[x0, y0, x1, y1]`` em pontos, no sistema do PyMuPDF da página
(origem no canto superior esquerdo da página inteira, sangria incluída).
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

APLICADO, NAO_APLICADO, INCERTO, NAO_SOLICITADA = "aplicado", "nao_aplicado", "incerto", "nao_solicitada"
STATUS = (APLICADO, NAO_APLICADO, INCERTO, NAO_SOLICITADA)
ROTULO = {APLICADO: "CORREÇÃO APLICADA", NAO_APLICADO: "NÃO APLICADO", INCERTO: "INCERTO",
          NAO_SOLICITADA: "ALTERAÇÃO NÃO SOLICITADA"}

# tipo do pedido, deduzido da anotação pelo código (extracao.py)
TIPOS = ("substituicao",   # riscado + inserção (resposta): trocar texto_marcado por texto_inserir
         "exclusao",       # riscado sem instrução, ou linha/caixa com "excluir": texto_marcado deve sumir
         "insercao",       # inserção sozinha: texto_inserir deve aparecer no ponto
         "palavra",        # marcação automática "Palavra: X | Página: N": a palavra X deve sair do trecho
         "realce",         # trecho marcado com instrução livre em `instrucao`
         "regiao")         # nota/caixa/desenho sobre uma área (pode ser figura): instrução livre


@dataclass
class Comentario:
    id: str                               # "c001"…, na ordem do PDF A
    pagina: int                           # página no PDF A
    tipo: str                             # um de TIPOS
    anotacoes: list[str] = field(default_factory=list)   # tipos PDF de origem ("StrikeOut", "Caret"…)
    autor: str = ""
    instrucao: str = ""                   # o texto do comentário do revisor (pode ser vazio)
    texto_marcado: str = ""               # o texto do PDF A sob a marcação
    texto_inserir: str = ""               # substituicao/insercao: o texto novo pedido
    retangulo: list[float] = field(default_factory=list)          # no PDF A
    # --- alinhamento (alinhamento.py) ---
    trecho_antes: str = ""                # texto_marcado com contexto, no PDF A (o marcado entre ⟦ ⟧)
    trecho_depois: str = ""               # o trecho correspondente no PDF B (o que mudou entre ⟦ ⟧)
    mudou: bool | None = None             # o trecho correspondente no B difere do A
    pagina_nova: int | None = None        # onde o trecho está no PDF B
    retangulos_novos: list[list[float]] = field(default_factory=list)   # um por linha, no PDF B, em pagina_nova
    tem_imagem: bool = False              # a região marcada cobre figura ou não tem texto: o juiz precisa ver
    recorte_antes: str = ""               # caminho relativo a Outputs/<livro>/ (PNG), quando existe
    recorte_depois: str = ""
    # --- veredito (triagem.py pelo código; juiz.py pelo modelo) ---
    status: str | None = None             # APLICADO | NAO_APLICADO | INCERTO; None = ainda vai ao juiz
    origem: str = ""                      # "codigo" | "juiz"
    categoria: str = ""                   # livre e curta: "alteração de texto", "tradução de imagem", "ajuste visual"…
    motivo: str = ""                      # uma frase: por que esse veredito


@dataclass
class Alteracao:
    """Mudança de texto no PDF B que nenhum comentário pediu (status sempre NAO_SOLICITADA)."""
    id: str                               # "a001"…
    pagina: int                           # página no PDF A (0 se o trecho só existe no B)
    pagina_nova: int                      # página no PDF B
    antes: str = ""                       # texto no A ("" = inserção)
    depois: str = ""                      # texto no B ("" = remoção)
    contexto: str = ""                    # algumas palavras em volta, no B
    retangulos_novos: list[list[float]] = field(default_factory=list)
    status: str = NAO_SOLICITADA
    motivo: str = ""


@dataclass
class Resultado:
    livro: str
    pdf_a: str
    pdf_b: str
    paginas_a: int = 0
    paginas_b: int = 0
    comentarios: list[Comentario] = field(default_factory=list)
    alteracoes: list[Alteracao] = field(default_factory=list)
    custo_usd: float = 0.0
    segundos: float = 0.0
    assinatura: str = ""                  # tamanho+data dos dois PDFs + versão: o mesmo par não é refeito

    def gravar(self, f: Path) -> None:
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp = f.with_suffix(".tmp")
        tmp.write_text(json.dumps(asdict(self), ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(f)

    @classmethod
    def ler(cls, f: Path) -> "Resultado":
        d = json.loads(f.read_text(encoding="utf-8"))
        d["comentarios"] = [_de(Comentario, c) for c in d.get("comentarios") or []]
        d["alteracoes"] = [_de(Alteracao, a) for a in d.get("alteracoes") or []]
        return _de(cls, d)


def _de(cls, d: dict):
    nomes = {f.name for f in fields(cls)}
    return cls(**{k: v for k, v in d.items() if k in nomes})


def pdfs_do_livro(livro: Path) -> tuple[Path, Path]:
    """(PDF A com comentários, PDF B corrigido) de uma pasta de livro; erro claro se faltar ou sobrar."""
    out = []
    for sub in ("cotejo", "correcao_aplicada"):
        ps = sorted((livro / sub).glob("*.pdf"))
        if len(ps) != 1:
            raise FileNotFoundError(f"{livro.name}: esperava 1 PDF em {sub}/, achei {len(ps)}")
        out.append(ps[0])
    return out[0], out[1]


INPUTS, OUTPUTS = "Inputs", "Outputs"
RAIZ = Path(__file__).resolve().parent.parent          # a pasta do projeto (onde ficam Inputs/ e Outputs/)


def dir_resultado(livro: Path) -> Path:
    """A pasta de resultado do livro: ``Outputs/<livro>``, irmã da pasta que contém os livros (``Inputs``)."""
    return livro.parent.parent / OUTPUTS / livro.name


def tem_resultado(livro: Path) -> bool:
    """O livro já tem PDF final em Outputs (então ``executar`` o ignora, a menos de ``--forcar``)."""
    d = dir_resultado(livro)
    return d.is_dir() and any(d.glob("*_cotejo.pdf"))
