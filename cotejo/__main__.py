"""python -m cotejo [executar|painel|status] [pasta]

Sem argumentos: coteja tudo o que está em Inputs/ e ainda não tem resultado em Outputs/.
"""
from __future__ import annotations

import argparse
import sys
import threading
import time
import webbrowser
from pathlib import Path

from .modelos import INPUTS, RAIZ

COMANDOS = ("executar", "painel", "status")


def main(argv=None) -> int:
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] not in COMANDOS + ("-h", "--help"):
        argv.insert(0, "executar")          # "python -m cotejo" e "python -m cotejo --painel" executam
    padrao = RAIZ / INPUTS
    ap = argparse.ArgumentParser(prog="cotejo", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("executar", help="coteja os livros da pasta que ainda não têm resultado")
    e.add_argument("pasta", type=Path, nargs="?", default=padrao, help="pasta dos livros, ou um livro (padrão: Inputs/)")
    e.add_argument("--forcar", action="store_true", help="refaz também os livros que já têm resultado em Outputs/")
    e.add_argument("--sem-juiz", action="store_true", help="só o código: o que ele não decide sai como incerto (custo zero)")
    e.add_argument("--sem-aplicados", action="store_true", help="o PDF final traz só as pendências, sem marcar o que foi aplicado")
    e.add_argument("--painel", action="store_true", help="abre o painel de progresso no navegador durante a execução")
    e.add_argument("--porta", type=int, default=8765)
    e.add_argument("--modelo", default="sonnet", help="modelo do juiz (claude -p --model); padrão sonnet")
    e.add_argument("--esforco", default="low", help="effort do juiz; padrão low")
    e.add_argument("--simultaneos", type=int, default=4, help="chamadas do juiz ao mesmo tempo, por livro")
    e.add_argument("--livros", type=int, default=3, help="livros processados ao mesmo tempo")
    e.add_argument("--lote", type=int, default=8, help="comentários de texto por chamada do juiz")
    p = sub.add_parser("painel", help="painel local de progresso (só leitura, nenhum token)")
    p.add_argument("pasta", type=Path, nargs="?", default=padrao)
    p.add_argument("--porta", type=int, default=8765)
    s = sub.add_parser("status", help="o progresso em texto")
    s.add_argument("pasta", type=Path, nargs="?", default=padrao)
    a = ap.parse_args(argv)
    pasta = a.pasta.resolve()
    if not pasta.is_dir():
        print(f"pasta não encontrada: {pasta}")
        return 2
    from . import painel

    if a.cmd == "painel":
        painel.servir(pasta, a.porta)
        return 0
    if a.cmd == "status":
        print("\n".join(painel.linhas_status(pasta)) or "nenhum livro")
        return 0
    from .coordenador import Opcoes, executar

    if a.painel:
        threading.Thread(target=painel.servir, args=(pasta, a.porta), kwargs={"log": lambda *_: None}, daemon=True).start()
        webbrowser.open(f"http://localhost:{a.porta}")
    t0 = time.time()
    rs = executar(pasta, Opcoes(modelo=a.modelo, esforco=a.esforco, simultaneos=a.simultaneos, lote=a.lote,
                                sem_juiz=a.sem_juiz, incluir_aplicados=not a.sem_aplicados, forcar=a.forcar), a.livros)
    if rs is None:
        return 1
    print(f"{len(rs)} livro(s) cotejado(s) em {time.time() - t0:.0f} s, US$ {sum(r.custo_usd for r in rs):.2f}")
    if a.painel:
        print(f"painel em http://localhost:{a.porta} (Ctrl+C encerra)")
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
