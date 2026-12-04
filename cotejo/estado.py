"""Progresso de um livro em ``resultado/estado.json``, regravado a cada evento e lido pelo painel (sem modelo).

Formato do arquivo::

    {"livro": str, "pid": int, "situacao": "rodando"|"concluido"|"erro", "inicio": epoch, "atualizado": epoch,
     "etapa": str, "etapas": [{"nome": str, "inicio": epoch, "fim": epoch|null}],
     "contagens": {"paginas", "paginas_identicas", "comentarios", "por_codigo", "no_juiz", "julgados",
                   "aplicado", "nao_aplicado", "incerto", "nao_solicitada"},
     "custo_usd": float, "juiz_feitos": int,
     "juiz_ativos": [{"id": str, "descricao": str, "modelo": str, "desde": epoch}],
     "eventos": ["HH:MM:SS texto", …],            # os últimos 40
     "pendentes": [{"id", "pagina", "pagina_nova", "status", "tipo", "instrucao", "motivo", "origem",
                    "recorte_antes", "recorte_depois"}],     # o que vai comentado no PDF final
     "saidas": {"pdf": str, "relatorio": str, "csv": str}, "erro": str}
"""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

ETAPAS = ("extração", "alinhamento", "triagem", "juiz", "saída")
ARQUIVO = "estado.json"


class Estado:
    def __init__(self, livro: Path, dir_res: Path):
        self.f = dir_res / ARQUIVO
        self._trava = threading.Lock()
        agora = time.time()
        self.d = {"livro": livro.name, "pid": os.getpid(), "situacao": "rodando", "inicio": agora,
                  "atualizado": agora, "etapa": "", "etapas": [], "contagens": {}, "custo_usd": 0.0,
                  "juiz_feitos": 0, "juiz_ativos": [], "eventos": [], "pendentes": [], "saidas": {}, "erro": ""}
        dir_res.mkdir(parents=True, exist_ok=True)
        self._gravar()

    def _gravar(self) -> None:
        self.d["atualizado"] = time.time()
        tmp = self.f.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.d, ensure_ascii=False), encoding="utf-8")
        for _ in range(5):                  # no Windows o painel pode estar lendo o arquivo
            try:
                tmp.replace(self.f)
                return
            except PermissionError:
                time.sleep(0.05)

    def _log(self, msg: str) -> None:
        self.d["eventos"] = (self.d["eventos"] + [f"{time.strftime('%H:%M:%S')} {msg}"])[-40:]

    def etapa(self, nome: str, msg: str = "") -> None:
        with self._trava:
            agora = time.time()
            if self.d["etapas"] and self.d["etapas"][-1]["fim"] is None:
                self.d["etapas"][-1]["fim"] = agora
            self.d["etapa"] = nome
            self.d["etapas"].append({"nome": nome, "inicio": agora, "fim": None})
            self._log(msg or nome)
            self._gravar()

    def evento(self, msg: str) -> None:
        with self._trava:
            self._log(msg)
            self._gravar()

    def contar(self, **k) -> None:
        with self._trava:
            self.d["contagens"].update(k)
            self._gravar()

    def somar(self, **k) -> None:
        with self._trava:
            for n, v in k.items():
                self.d["contagens"][n] = self.d["contagens"].get(n, 0) + v
            self._gravar()

    # --- juiz: uma chamada ao modelo em andamento ---
    def juiz_inicio(self, id: str, descricao: str, modelo: str = "") -> None:
        with self._trava:
            self.d["juiz_ativos"].append({"id": id, "descricao": descricao, "modelo": modelo, "desde": time.time()})
            self._gravar()

    def juiz_fim(self, id: str, custo_usd: float = 0.0, msg: str = "") -> None:
        with self._trava:
            self.d["juiz_ativos"] = [a for a in self.d["juiz_ativos"] if a["id"] != id]
            self.d["juiz_feitos"] += 1
            self.d["custo_usd"] = round(self.d["custo_usd"] + (custo_usd or 0), 4)
            if msg:
                self._log(msg)
            self._gravar()

    def pendentes(self, itens: list[dict]) -> None:
        with self._trava:
            self.d["pendentes"] = itens
            self._gravar()

    def fim(self, saidas: dict | None = None, erro: str = "") -> None:
        with self._trava:
            agora = time.time()
            if self.d["etapas"] and self.d["etapas"][-1]["fim"] is None:
                self.d["etapas"][-1]["fim"] = agora
            self.d.update(situacao="erro" if erro else "concluido", erro=erro, juiz_ativos=[],
                          saidas=saidas or self.d["saidas"])
            self._log("ERRO: " + erro if erro else "concluído")
            self._gravar()
