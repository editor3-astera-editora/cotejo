"""O coordenador: código Python, sem agente orquestrador. Encadeia as etapas de um livro e roda livros em paralelo.

    extração (2 processos: PDF A e PDF B) → alinhamento → triagem → juiz (claude -p, só o resíduo, em lotes
    paralelos) → saída (PDF final, relatório, CSV)
"""
from __future__ import annotations

import time
import traceback
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from . import alinhamento, juiz, saida, triagem
from .estado import Estado
from .extracao import extrair
from .modelos import APLICADO, INCERTO, NAO_APLICADO, Resultado, dir_resultado, pdfs_do_livro, tem_resultado

VERSAO = "2"


@dataclass
class Opcoes:
    modelo: str = "sonnet"
    esforco: str = "low"
    simultaneos: int = 4            # chamadas do juiz ao mesmo tempo, por livro
    lote: int = 8                   # comentários de texto por chamada do juiz
    sem_juiz: bool = False          # só o código: o resíduo sai como INCERTO
    incluir_aplicados: bool = True     # o PDF final marca também o que foi aplicado
    forcar: bool = False            # refaz o livro que já tem resultado em Outputs


def livros_de(pasta: Path) -> list[Path]:
    eh = lambda d: (d / "cotejo").is_dir() and (d / "correcao_aplicada").is_dir()  # noqa: E731
    if eh(pasta):
        return [pasta]
    return sorted(d for d in pasta.iterdir() if d.is_dir() and eh(d))


def _assinatura(a: Path, b: Path, op: Opcoes) -> str:
    sa, sb = a.stat(), b.stat()
    return (f"v{VERSAO}|{sa.st_size}|{sa.st_mtime_ns}|{sb.st_size}|{sb.st_mtime_ns}|{op.modelo}|{op.esforco}|"
            f"{op.sem_juiz}|{op.incluir_aplicados}")


def _pendentes(res: Resultado) -> list[dict]:
    out = [{"id": c.id, "pagina": c.pagina, "pagina_nova": c.pagina_nova, "status": c.status, "tipo": c.tipo,
            "instrucao": c.instrucao or c.texto_inserir[:200] or c.texto_marcado[:200], "motivo": c.motivo,
            "origem": c.origem, "recorte_antes": c.recorte_antes, "recorte_depois": c.recorte_depois}
           for c in res.comentarios if c.status != APLICADO]
    out += [{"id": a.id, "pagina": a.pagina, "pagina_nova": a.pagina_nova, "status": a.status, "tipo": "alteracao",
             "instrucao": f"{a.antes[:150] or '∅'} → {a.depois[:150] or '∅'}", "motivo": a.motivo, "origem": "codigo",
             "recorte_antes": "", "recorte_depois": ""} for a in res.alteracoes]
    return out


def processar(livro: Path, op: Opcoes, processos: ProcessPoolExecutor | None = None, log=print) -> Resultado | None:
    dr = dir_resultado(livro)
    try:
        pa, pb = pdfs_do_livro(livro)
    except FileNotFoundError as e:
        log(f"{livro.name}: {e}")
        return None
    ass = _assinatura(pa, pb, op)
    f_res = dr / "cotejo.json"
    if not op.forcar and tem_resultado(livro):
        log(f"{livro.name}: já tem resultado em {dr.parent.name}/ — ignorado (--forcar refaz)")
        return None
    t0 = time.time()
    est = Estado(livro, dr)
    try:
        est.etapa("extração", f"extraindo {pa.name} e {pb.name}")
        if processos is not None:
            fa, fb = processos.submit(extrair, str(pa), True), processos.submit(extrair, str(pb))
            A, B = fa.result(), fb.result()
        else:
            A, B = extrair(str(pa), True), extrair(str(pb))
        est.contar(paginas=B["paginas"], comentarios=len(A["comentarios"]))
        if A["paginas"] != B["paginas"]:
            est.evento(f"atenção: {A['paginas']} páginas no comentado e {B['paginas']} no corrigido")

        est.etapa("alinhamento", f"{len(A['tokens'])} × {len(B['tokens'])} palavras")
        comentarios, alteracoes, info = alinhamento.alinhar(A, B)
        res = Resultado(livro=livro.name, pdf_a=str(pa), pdf_b=str(pb), paginas_a=A["paginas"], paginas_b=B["paginas"],
                        comentarios=comentarios, alteracoes=alteracoes, assinatura=ass)
        est.contar(paginas_identicas=info["paginas_identicas"], nao_solicitada=len(alteracoes))

        est.etapa("triagem")
        triagem.triar(comentarios)
        residuo = [c for c in comentarios if c.status is None]
        est.contar(por_codigo=len(comentarios) - len(residuo), no_juiz=len(residuo), julgados=0)
        est.evento(f"{len(comentarios) - len(residuo)} de {len(comentarios)} comentários resolvidos por código; "
                   f"{len(residuo)} vão ao juiz")

        est.etapa("juiz", f"{len(residuo)} comentário(s) no juiz ({op.modelo}, effort {op.esforco})" if residuo
                  else "nada para o juiz")
        if residuo and op.sem_juiz:
            for c in residuo:
                c.status, c.origem, c.motivo = INCERTO, "codigo", "o código não decide e o juiz não foi executado (--sem-juiz)"
        elif residuo:
            alinhamento.recortar([c for c in residuo if c.tem_imagem], A, B, dr)
            res.custo_usd = round(juiz.julgar(residuo, dr, est, modelo=op.modelo, esforco=op.esforco,
                                              simultaneos=op.simultaneos, lote=op.lote), 4)

        est.etapa("saída")
        alinhamento.recortar([c for c in comentarios if c.status != APLICADO], A, B, dr)
        res.segundos = round(time.time() - t0, 1)
        res.gravar(f_res)
        saidas = saida.gerar(res, dr, incluir_aplicados=op.incluir_aplicados)
        conta = lambda s: sum(1 for c in comentarios if c.status == s)  # noqa: E731
        est.contar(aplicado=conta(APLICADO), nao_aplicado=conta(NAO_APLICADO), incerto=conta(INCERTO),
                   nao_solicitada=len(alteracoes))
        est.pendentes(_pendentes(res))
        est.fim(saidas)
        log(f"{livro.name}: {len(comentarios)} comentários → {conta(APLICADO)} aplicados, {conta(NAO_APLICADO)} não "
            f"aplicados, {conta(INCERTO)} incertos; {len(alteracoes)} alterações não solicitadas; "
            f"{len(residuo)} no juiz, US$ {res.custo_usd:.2f}, {res.segundos:.0f} s\n    {saidas['pdf']}")
        return res
    except Exception as e:  # noqa: BLE001 - um livro com erro não derruba os outros
        est.fim(erro=f"{type(e).__name__}: {e}")
        log(f"{livro.name}: ERRO {type(e).__name__}: {e}\n{traceback.format_exc()}")
        return None


def executar(pasta: Path, op: Opcoes, livros_simultaneos: int = 3, log=print) -> list[Resultado] | None:
    """Coteja os livros de ``pasta`` que ainda não têm resultado. ``None`` = não há livro na pasta."""
    livros = livros_de(pasta)
    if not livros:
        log(f"nenhum livro em {pasta} (cada livro é uma subpasta com as pastas cotejo/ e correcao_aplicada/)")
        return None
    n = max(1, min(livros_simultaneos, len(livros)))
    with ProcessPoolExecutor(max_workers=2 * n) as processos, ThreadPoolExecutor(max_workers=n) as fios:
        return [r for r in fios.map(lambda lv: processar(lv, op, processos, log), livros) if r]
