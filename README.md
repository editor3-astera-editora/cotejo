# Cotejo

Confere se as correções pedidas num PDF comentado foram aplicadas no PDF corrigido e devolve um terceiro PDF, já
marcado, para o editor conferir.

O coordenador é código Python. A maior parte dos comentários é decidida por código, sem custo; o modelo
(`claude -p`, Sonnet, effort low) só julga o que o código não consegue decidir.

## Como usar

1. Coloque cada livro em `Inputs/`, numa subpasta com o nome do livro:

   ```
   Inputs/
     312. Didatica/
       cotejo/              um PDF: o arquivo com os comentários do revisor
       correcao_aplicada/   um PDF: o arquivo corrigido, sem comentários
   ```

2. Rode, na pasta do projeto:

   ```
   python -m cotejo
   ```

   No Windows, dois cliques em `rodar.bat` fazem o mesmo.

3. Pegue o resultado em `Outputs/<nome do livro>/`:

   | Arquivo | O que é |
   |---|---|
   | `<nome do PDF corrigido>_cotejo.pdf` | o PDF final, para o editor |
   | `relatorio.html` | todos os vereditos, com o trecho antes e depois |
   | `vereditos.csv` | o mesmo em planilha, com a coluna `gabarito` para rotular à mão |
   | `cotejo.json`, `estado.json`, `recortes/` | dados do pipeline e do painel |

O livro que já tem resultado em `Outputs/` é ignorado. Para refazer, apague a pasta dele em `Outputs/` ou use
`--forcar`.

## O PDF final

É uma cópia do PDF corrigido (o original não é alterado) com cada item realçado na cor do veredito:

| Cor | Veredito | Significado |
|---|---|---|
| vermelho | NÃO APLICADO | o pedido do revisor não foi atendido |
| laranja | INCERTO | não foi possível confirmar: conferir à mão |
| azul | ALTERAÇÃO NÃO SOLICITADA | o texto mudou sem que houvesse pedido |
| verde | CORREÇÃO APLICADA | o pedido do revisor foi atendido |

- Cada item tem uma etiqueta colorida na margem, na altura do trecho.
- O comentário (clique no realce) traz o veredito, o pedido original do revisor e o motivo.
- Os marcadores do leitor de PDF listam os itens por veredito e levam à página.
- A última página é um resumo com a legenda e as contagens.

As etiquetas são desenhadas na página, então o arquivo serve para conferência, não como prova para seguir adiante.

## Comandos e opções

```
python -m cotejo                         coteja o que está em Inputs/ e ainda não tem resultado
python -m cotejo --painel                o mesmo, com o painel de progresso aberto no navegador
python -m cotejo executar <pasta>        outra pasta de livros, ou um livro só
python -m cotejo painel                  só o painel (não gasta token)
python -m cotejo status                  o progresso em texto
```

| Opção | Efeito |
|---|---|
| `--forcar` | refaz também os livros que já têm resultado |
| `--sem-juiz` | só o código, custo zero: o que ele não decide sai como incerto |
| `--sem-aplicados` | o PDF final traz só as pendências |
| `--modelo`, `--esforco` | modelo e effort do juiz (padrão `sonnet`, `low`) |
| `--simultaneos`, `--lote` | chamadas do juiz ao mesmo tempo (4) e comentários por chamada (8) |
| `--livros` | livros processados ao mesmo tempo (3) |

## Instalação

- Python 3.12 ou mais novo
- `pip install -r requirements.txt` (PyMuPDF e pytest)
- Claude Code instalado e logado (`claude` no PATH); dispensável com `--sem-juiz`

## Como funciona

| Etapa | Arquivo | O que faz |
|---|---|---|
| extração | `cotejo/extracao.py` | Lê o texto dos dois PDFs pela área de corte, sem cabeçalho nem rodapé. Agrupa os comentários (riscado + inserção = substituição) e define o tipo do pedido. |
| alinhamento | `cotejo/alinhamento.py` | Compara o livro inteiro palavra a palavra, o que ignora refluxo e hifenização. Acha o trecho de cada comentário no PDF corrigido. O que mudou sem comentário vira alteração não solicitada. |
| triagem | `cotejo/triagem.py` | Dá o veredito por código quando há evidência literal (o texto pedido está lá, o trecho riscado saiu, nada mudou). |
| juiz | `cotejo/juiz.py` | Manda o resíduo ao `claude -p`, em lotes paralelos. Só recebe imagem quando o pedido é sobre figura ou ajuste visual. |
| saída | `cotejo/saida.py` | Gera o PDF final, o relatório e a planilha. |

`cotejo/coordenador.py` encadeia as etapas e roda os livros em paralelo; `cotejo/painel/` é o painel local;
`cotejo/modelos.py` e `cotejo/estado.py` definem os dados trocados entre as etapas.

Regra de segurança: o código só diz "aplicada" com evidência literal, e o juiz responde "incerto" na dúvida. O erro
caro é marcar como aplicada uma correção que não foi feita.

## Testes

```
python -m pytest
```

Os testes criam dois PDFs pequenos com o PyMuPDF (um comentário de cada tipo) e rodam o pipeline inteiro numa pasta
temporária. Não gastam token: o juiz é desligado ou simulado. Cobrem:

- tipo e agrupamento dos comentários, e o veredito de cada um por código;
- localização do trecho no PDF corrigido e detecção de alteração não solicitada;
- ausência de falso alarme quando os dois PDFs são iguais, e com hifenização diferente;
- resultado em `Outputs/<livro>/`, sem tocar em `Inputs/`;
- as marcações do PDF final, o CSV e o JSON;
- livro com resultado ignorado, `--forcar`, pasta sem livros e livro com PDF sobrando;
- juiz simulado (só o resíduo é enviado) e juiz com falha (vira incerto);
- linha de comando e painel, incluindo a recusa de caminhos fora de `Outputs/`.

O que os testes não cobrem: a chamada real ao `claude -p` e a qualidade dos vereditos do juiz. Para medir o acerto
em livros reais, preencha a coluna `gabarito` do `vereditos.csv` e compare com a coluna `status`.

## Repositório

Os PDFs de `Inputs/` e tudo o que está em `Outputs/` ficam fora do git (`.gitignore`); só os `.gitkeep` das duas
pastas são versionados.
