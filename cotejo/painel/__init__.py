"""``python -m cotejo painel <raiz>``: página local, só de leitura, com o progresso de cada livro.

Sem dependência nem rede: o ``http.server`` do Python serve ``painel.html`` (um arquivo só, SVG com traço à mão) e
``/estado`` — a junção dos ``resultado/estado.json`` que o coordenador grava a cada evento (``estado.py``). Nenhum
modelo é chamado: abrir, olhar e fechar o painel não custa token.

``raiz`` é a pasta que contém os livros; se ela própria for um livro, o painel mostra só ele.
"""
from __future__ import annotations

import json
import os
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote

from ..estado import ARQUIVO, ETAPAS
from ..modelos import dir_resultado

PORTA = 8765
HTML = Path(__file__).with_name("painel.html")
TIPOS = {".png": "image/png", ".pdf": "application/pdf", ".html": "text/html; charset=utf-8",
         ".csv": "text/csv; charset=utf-8"}
ORDEM = {"rodando": 0, "erro": 1, "interrompido": 1, "concluido": 2, "sem execução": 3}


def pid_vivo(pid) -> bool:
    """O processo ``pid`` ainda roda (sem dependência externa)."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.OpenProcess.restype = wintypes.HANDLE
        k.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        k.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
        k.CloseHandle.argtypes = (wintypes.HANDLE,)
        h = k.OpenProcess(0x1000, False, pid)           # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return ctypes.get_last_error() == 5         # acesso negado: existe, mas é de outro usuário
        try:
            cod = wintypes.DWORD()
            return bool(k.GetExitCodeProcess(h, ctypes.byref(cod))) and cod.value == 259   # STILL_ACTIVE
        finally:
            k.CloseHandle(h)
    try:
        os.kill(pid, 0)
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def _e_livro(p: Path) -> bool:
    return (p / "cotejo").is_dir() and (p / "correcao_aplicada").is_dir()


def livros(raiz: Path) -> list[Path]:
    """As pastas de livro de ``raiz`` (ou a própria raiz, se ela for um livro)."""
    raiz = Path(raiz)
    if _e_livro(raiz):
        return [raiz]
    try:
        return sorted(p for p in raiz.iterdir() if p.is_dir() and _e_livro(p))
    except OSError:
        return []


def _ler(f: Path) -> dict | None:
    for _ in range(3):                      # o coordenador pode estar trocando o arquivo neste instante
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
            return d if isinstance(d, dict) else None
        except FileNotFoundError:
            return None
        except (OSError, ValueError):
            time.sleep(0.03)
    return None


def _url(livro: Path, arq) -> str:
    """A rota ``/arquivo`` de um caminho de ``resultado/`` (relativo a ela ou absoluto); "" se não existe ali."""
    if not arq:
        return ""
    base = dir_resultado(livro).resolve()
    p = Path(str(arq))
    try:
        rel = (p if p.is_absolute() else base / p).resolve().relative_to(base)
    except (OSError, ValueError):
        return ""
    if rel.suffix.lower() not in TIPOS or not (base / rel).is_file():
        return ""
    return f"/arquivo?livro={quote(livro.name)}&arq={quote(rel.as_posix())}"


def estado_livro(livro: Path) -> dict:
    """O ``estado.json`` do livro com o que o painel mostra já calculado (segundos, trilha, links)."""
    d = _ler(dir_resultado(livro) / ARQUIVO)
    if not d:
        return {"livro": livro.name, "pasta": livro.name, "situacao": "sem execução", "trilha": [], "eventos": [],
                "juiz_ativos": [], "contagens": {}, "pendentes": [], "saidas": {}}
    agora = time.time()
    if d.get("situacao") == "rodando" and not pid_vivo(d.get("pid")):
        d = {**d, "situacao": "interrompido", "juiz_ativos": [],
             "erro": d.get("erro") or "o processo do cotejo não está mais rodando: rode o livro de novo"}
    fim = agora if d.get("situacao") == "rodando" else d.get("atualizado") or agora
    feitas = {e.get("nome"): e for e in d.get("etapas") or [] if isinstance(e, dict)}
    nomes = list(ETAPAS) + [n for n in feitas if n not in ETAPAS]
    trilha = []
    for nome in nomes:
        e = feitas.get(nome)
        sit = "futura" if e is None else "atual" if e.get("fim") is None else "feita"   # interrompido: parou nela
        trilha.append({"nome": nome, "situacao": sit,
                       "segundos": round((e.get("fim") or fim) - e.get("inicio", fim), 1) if e else None})
    return {**d, "livro": d.get("livro") or livro.name, "pasta": livro.name, "trilha": trilha,
            "segundos": round(fim - (d.get("inicio") or fim), 1),
            "parado_ha_s": round(agora - (d.get("atualizado") or agora), 1),
            "juiz_ativos": [{**a, "segundos": round(agora - (a.get("desde") or agora), 1)}
                            for a in d.get("juiz_ativos") or []],
            "pendentes": [{**p, "recorte_antes": _url(livro, p.get("recorte_antes")),
                           "recorte_depois": _url(livro, p.get("recorte_depois"))}
                          for p in d.get("pendentes") or [] if isinstance(p, dict)],
            "saidas": {k: u for k, v in (d.get("saidas") or {}).items() if (u := _url(livro, v))}}


def estado(raiz: Path) -> dict:
    """O estado de todos os livros de ``raiz`` (o JSON de ``/estado``)."""
    raiz = Path(raiz)
    ls = [estado_livro(p) for p in livros(raiz)]
    ls.sort(key=lambda x: (ORDEM.get(x.get("situacao"), 4), x["pasta"]))
    tot = {k: sum((x.get("contagens") or {}).get(k) or 0 for x in ls)
           for k in ("comentarios", "aplicado", "nao_aplicado", "incerto", "nao_solicitada")}
    return {"raiz": str(raiz), "nome": raiz.name, "agora": time.time(), "livros": ls, "totais": tot,
            "custo_usd": round(sum(x.get("custo_usd") or 0 for x in ls), 4)}


def linhas_status(raiz: Path) -> list[str]:
    """O mesmo estado em texto, uma linha por livro, para o terminal."""
    L = []
    for x in estado(raiz)["livros"]:
        if x["situacao"] == "sem execução":
            L.append(f"{x['pasta'][:34]:34} sem execução")
            continue
        c = x.get("contagens") or {}
        n = lambda k: c.get(k, "-")         # noqa: E731
        L.append(f"{x['pasta'][:34]:34} {x['situacao']:12} {x.get('etapa') or '-':11} {x.get('segundos', 0):6.0f} s  "
                 f"US$ {x.get('custo_usd') or 0:5.2f}  coment. {n('comentarios')}  código {n('por_codigo')}  "
                 f"juiz {n('julgados')}/{n('no_juiz')}  aplic. {n('aplicado')}  não aplic. {n('nao_aplicado')}  "
                 f"incerto {n('incerto')}  não solic. {n('nao_solicitada')}"
                 + (f"\n    ERRO: {x['erro']}" if x.get("erro") else ""))
    return L


def arquivo(raiz: Path, livro: str, arq: str) -> Path | None:
    """O arquivo pedido pelo painel, só de dentro de ``resultado/`` do livro e só dos tipos de ``TIPOS``."""
    alvo = next((p for p in livros(raiz) if p.name == livro), None)
    if alvo is None or not arq:
        return None
    base = dir_resultado(alvo).resolve()
    try:
        f = (base / arq).resolve()
        f.relative_to(base)
    except (OSError, ValueError):
        return None
    return f if f.suffix.lower() in TIPOS and f.is_file() else None


def servir(raiz: Path, porta: int = PORTA, log=print) -> None:
    raiz = Path(raiz)
    if not raiz.is_dir():
        raise FileNotFoundError(f"pasta não encontrada: {raiz}")

    class H(BaseHTTPRequestHandler):
        def _enviar(self, corpo: bytes, tipo: str, code: int = 200) -> None:
            self.send_response(code)
            self.send_header("Content-Type", tipo)
            self.send_header("Content-Length", str(len(corpo)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(corpo)

        def do_GET(self):                   # noqa: N802
            rota, _, consulta = self.path.partition("?")
            if rota == "/estado":
                try:
                    corpo = json.dumps(estado(raiz), ensure_ascii=False).encode("utf-8")
                except Exception as e:      # noqa: BLE001 - o painel nunca cai por um livro ilegível
                    corpo = json.dumps({"erro": f"{type(e).__name__}: {e}", "livros": []}).encode("utf-8")
                self._enviar(corpo, "application/json; charset=utf-8")
            elif rota == "/arquivo":
                q = parse_qs(consulta)
                f = arquivo(raiz, (q.get("livro") or [""])[0], (q.get("arq") or [""])[0])
                if f is None:
                    self._enviar(b"nao encontrado", "text/plain; charset=utf-8", 404)
                else:
                    self._enviar(f.read_bytes(), TIPOS[f.suffix.lower()])
            elif rota in ("/", "/index.html"):
                self._enviar(HTML.read_bytes(), "text/html; charset=utf-8")
            else:
                self._enviar(b"nao encontrado", "text/plain; charset=utf-8", 404)

        def log_message(self, *_):          # silencioso
            return

    srv = ThreadingHTTPServer(("127.0.0.1", porta), H)
    log(f"painel do cotejo: http://localhost:{porta}  (Ctrl+C encerra; só leitura, nenhum token)")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
