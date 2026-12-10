---
name: editorial-missao
description: Linha editorial do canal Missão em Cortes (cortes do Partido Missão/MBL) e os agentes que decidem conteúdo. Use sempre que for escrever, avaliar ou mudar título de vídeo, texto_thumb, descrição/tags (08), o prompt de segmentação (03, prompts/segmentacao.md), o revisor de conteúdo (11_revisor.py), o editor (_editor.py), as grafias oficiais (config/grafias.json, _grafias.py), a regra de quarentena/descartado, ou o Curador (13_curador.py — escolha de vídeos, estoque, fila, agendamento das 17h). Use também quando a dúvida for "esse título distorce a fala?", "esse corte se sustenta sozinho?" ou "qual canal/personagem o canal cobre?", mesmo que o pedido não cite nenhum script.
---

# Editorial — Missão em Cortes

## Regra nº 0: só política, e o filtro vem antes do custo (22/11/2026)

O canal corta **só a confusão do mundo político brasileiro**, que é o que dá view: brigas e rachas entre políticos e partidos, problemas de partido, escândalos, crimes, prisões e solturas ("Daniel Vorcaro vai ser solto?"), investigações, votações polêmicas, eleição, crise do governo e previsões concretas de crise ("Lula terá colapso fiscal em 2027?"). **Não conta**, mesmo encostando em política: teoria e ideologia abstrata ("o comunismo jamais existiu"), história, economia de livro, comportamento, vida pessoal, relacionamento, futebol, religião, entretenimento. **Live sem esses temas não gera corte nenhum.**

Texto único da régua: `_politica.CRITERIO`. Ela entra em quatro lugares, do mais barato pro mais caro:
1. **Curador (13)**: o prompt traz a régua; o assunto decide, não o formato (podcast de variedades não vale).
2. **Portão (`_politica.checar`, começo do 03, antes da segmentação paga)**: o Haiku 5.5 lê a transcrição compactada por minuto (~50K tokens, **~US$ 0,005** por live de 2-3h) e só mede `minutos` de política e `temas` concretos; quem decide é o código: passa com **≥ 20 min E ≥ 2 temas** (`MINUTOS_MIN`/`TEMAS_MIN`, chute; sem exigir fração da live: variedades com 20-30 min de política boa passa, o 03 e o 11 filtram o resto). Resposta cortada (`max_tokens`) ou sem texto = `RuntimeError` (falha, não "sem política"), sem gravar `politica.json`. Não passou → o 03 sai com `EXIT_SEM_POLITICA` (4), o `pipeline.py` para **sem falha**, o Curador marca a sugestão `expirada` ("descartada no portão: …"). Veredito em `<pasta>/politica.json` (hash da transcrição + critério: não paga de novo). Reaproveitar blocos já pagos não passa pelo portão. Furar: `pipeline.py <stem> --sem-portao`.
3. **03**: regra rígida "Só política" no `prompts/segmentacao.md`; zero blocos é resposta válida (o 03 também para com `EXIT_SEM_POLITICA`).
4. **Revisor (11)**: checagem `fora_de_pauta` → `descartado`.

Caso real: o podcast do Arthur do Val com o Fernando Gil (162 min) custou US$ 3,48 e virou cortes sobre Flamengo, swing, traição e "prima da namorada".

O canal pega lives/entrevistas longas das figuras do Partido Missão (legenda 14) — Renan Santos, Kim Kataguiri, Arthur do Val, Guto Zacarias, Amanda Vettorazzo — e gera vários cortes de **3 a 30 min** (a duração é a do assunto, sem alvo), cada um sobre **um único assunto**, mais um Short por bloco. Tudo o que é texto público (título, thumb, descrição) segue as regras abaixo, e os agentes (revisor, editor, Curador) existem pra aplicá-las sem o Gu precisar olhar cada vídeo.

## Regra nº 1: coerência acima da duração (26/10/2026, alta prioridade)

O tamanho do corte é o tamanho do assunto. Nunca cortar no meio da fala.

- **Longos: sem duração-alvo (31/10/2026)**. O tamanho é o do assunto, de **3 a 30 min** (mínimo 5 → 3 em 02/11/2026: cortes curtos têm a melhor retenção do canal), sempre começando e terminando em ponto natural e fechando o raciocínio. O mínimo era 8 (anúncio no meio), mas isso só vale depois do YPP: até lá, nada de esticar assunto pra chegar a 8. Mínimo de 3 (`_fronteira.LONGO_MIN`), máximo de 30. Assunto que passa de 30 min vira **Parte 1 e Parte 2** (campo `parte`, título termina com "(Parte N)"), divididas num ponto natural — nunca no meio.
- **Não existe faixa a perseguir**: o 03 não pede variar nem avisa "todos na mesma faixa". As faixas (curto 3-10, médio 10-20, longo 20-30) só servem pra medir **minutos assistidos por view** e retenção (resumo semanal do 17, skill `youtube-compliance`).
- **Início e fim sempre em ponto natural**: fim de frase ou de raciocínio, pelos tempos das palavras (`words.json`) e as pausas. Quem garante é código (`scripts/_fronteira.py`, $0): o 03 encaixa os tempos do LLM no fim de frase + pausa mais perto (até 30s); o padding do 04 não vaza pra frase vizinha; o 04b nunca parte palavra, não mexe nos primeiros 30s nem nos últimos 20s (a frase de impacto que fecha o vídeo).
  - Fim natural = palavra termina com `.` `!` `?` e tem ≥ 0,5s de pausa depois; ou não tem pontuação e a pausa é ≥ 1,2s (whisper às vezes não pontua). Vírgula ou reticências + pausa **não** é fim.
- **Shorts: até 3 min** (limite do YouTube), **ideal 30-90s**, sempre fechando uma ideia completa — gancho, desenvolvimento e conclusão — e terminando numa **frase de impacto**. Campo `short` do bloco (o 10 usa ele; blocos antigos sem `short` usam o cold open).
  - **Mesma regra de ponto natural dos longos (06/11/2026)**: o 10 encaixa sozinho início e fim do Short em fim de frase com pausa (`_fronteira.encaixar_short`: o reencaixe do revisor, até 1 min de cada ponta, entre 15s e 3 min) e grava os tempos no `short` do `blocos.json` (bloco antigo: cria o `short` e o cold open do longo fica intacto). Nenhum ponto natural serviu → `revisar: true` + `motivo_revisar` no `shorts.json`. **Antes da fila**, o 09 passa o Short de novo pelo revisor de fronteira ($0, `fronteira_short`): começa ou termina no meio da frase → não sobe. Caso real: 3 dos 11 Shorts gerados em 06/11 terminavam no meio da frase. **Liberação à mão**: `"fronteira_conferida": true` no `short` do bloco = o Gu ouviu e liberou os tempos (ex.: frase de impacto com pausa curta depois, que o encaixe empurraria pra frase seguinte); o 10 não reencaixa e o 09 aceita. Só com ok do Gu.
- **Revisor (11) reprova** corte que começa ou termina no meio de frase (confere as últimas palavras e se há pausa depois, antes da chamada paga). Reprovou → **reajusta o ponto de corte sozinho** e refaz o bloco (`pipeline.py --bloco=N`). Se o ponto natural mais perto não serve, tenta o próximo fim/começo de frase antes ou depois (até 5 min, `_fronteira.reencaixar`). **Nunca pede revisão manual de ponto de corte** (02/11/2026).
- **Duração no banco**: `blocos.duracao_min` (real, dos tempos encaixados) + `blocos.faixa_duracao` (`curto`/`medio`/`longo`/`fora`). O Analista (12) mostra retenção e horas assistidas por faixa, e o resumo semanal (17) abre com minutos assistidos por view por faixa (`_fronteira.faixa_do_video`, que desconta a montagem; abaixo de 3 = `abaixo_3`). O objetivo é achar a duração ideal pro nosso público.
- **Bloco de venda nunca vira corte, em qualquer duração (02/11/2026).** Bloco cujo assunto é vender, fazer propaganda, patrocinar ou divulgar produto ou curso (do apresentador ou de terceiros: curso, livro, documentário, show, loja, cupom, sessão de autógrafos) é descartado, mesmo que tenha 3+ min e um gancho político. Caso real: o "Congresso do Espetáculo" (curso do Renan, 3,2 min) na live do boicote. Diferente da propaganda no meio de um assunto que continua (essa sai pelo `remover`, abaixo). Onde mora: `prompts/segmentacao.md` (critério 1) e o critério `corte_sem_sentido` do `11_revisor` (bloco de venda → `descartado`).
- **Nenhum corte abre com propaganda ou patrocínio da live original** (Valete Plus, revista, festival, cupom, "deixa o like / se inscreve"). Propaganda no meio do corte é ok. Quem garante é o código (`_fronteira.pular_propaganda`, termos em `config/propaganda.json`, $0): se um termo aparece nos primeiros 30s, o início vai pra 1ª frase depois da propaganda — no 03 (ao segmentar) e no 11 (reajusta e refaz o bloco; sem ela o corte fica < 3 min → `quarentena`). Também está no prompt do 03. Fala sobre o produto sem nenhum termo (ex.: "o autor da revista é um baita antipetista") passa: o código não pega. **Propaganda no meio de um assunto que continua depois** (o assunto antes e depois dela é o mesmo): o bloco cobre os dois lados e o campo `remover` do bloco tira a propaganda no polimento (04b; ver `docs/pipeline.md`). Caso real: o bloco 03 do Renan pós-eleição (voto útil → 5 min de Valete → Marçal).
- **Leitura de Pix, superchat ou doação nunca vira bloco (06/11/2026)**, em qualquer duração (nome do doador, valor, agradecimento, mensagem paga lida). Pix **no meio de um assunto que continua** depois dele: o bloco cobre os dois lados e o **04b remove a leitura** (critério 4 do `PROMPT_SISTEMA`; nunca nos primeiros 30s nem nos últimos 20s). Mensagem do chat que é a pergunta que puxa o assunto não sai. Onde mora: `prompts/segmentacao.md` (regras rígidas), `04b_polir.PROMPT_SISTEMA` e o `corte_sem_sentido` do `11_revisor` (→ `descartado`). Guarda: `tests/test_regras_editoriais.py`.
- **Toda fala citada na descrição ("Principais momentos") está DENTRO do trecho do vídeo.** O 03 pede ganchos literais do próprio bloco; o revisor (11) confere cada item na transcrição do corte (`momentos_fora`) e o que estiver fora **sai sozinho** do `descricoes.txt` e dos `ganchos` do `blocos.json` ($0, sem refazer vídeo). Se 2+ e mais da metade estavam fora → `quarentena` ("confira os tempos do bloco": sinal de tempos trocados). O editor também só cita fala do trecho. (Caso real: no bloco 03 do Renan pós-eleição o LLM deu tempos de um trecho e frases de outro, e a descrição citava falas de 8 min antes.)

## Atualidade: nada que já se resolveu (06/11/2026)

Trecho cujo valor depende de algo que **já se resolveu** (ou terá se resolvido quando for ao ar) **não vira corte nem Short**: previsão ou aposta sobre resultado já conhecido, debate de eleição encerrada, apuração/cobertura ao vivo de resultado, pesquisa superada pelo resultado. **Não é datado**: opinião, análise ou crítica que continua valendo (balanço de uma derrota, lição tirada dela, tese sobre um político), mesmo citando a eleição. Na dúvida, não é datado. Texto único do critério: `_atualidade.CRITERIO`.

- **03**: não cria o bloco (cita em `observacoes`); se criar, `score_potencial` ≤ 3. Recebe `DATA DA LIVE (aprox.)` (data da pasta) e `HOJE` na mensagem.
- **11**: checagem `datado` → `descartado` (mesmas datas na mensagem).
- **09, antes de cada Short** (o Short sai dias depois do longo): no envio real, `_atualidade.checar_short` julga a fala do Short **na data do horário dele** (Sonnet 5.5, ~US$ 0,002, evento `09_atualidade`, agente revisor, passa pelo orçamento da live). Datado → `"arquivado": true` + `"motivo"` no `shorts.json` (só o Short; o bloco do longo publicado fica igual) e o plano é refeito sem ele. Checagem que falha (ou recusa do modelo) → o Short não sobe nesta rodada (evento `aviso` no painel). O `--dry-run` não paga a checagem. O `--max` corta antes da checagem: Short datado ocupa a vaga, a rodada pode subir menos que o `--max`.
- Caso real (06/11/2026): 5 Shorts do 2º turno arquivados à mão (debate da Band, apuração ao vivo, pesquisa pré-turno); análises pós-resultado passaram.

## Títulos: busca de cauda longa (31/10/2026)

O canal pequeno vive de **busca** (80% das views em out/2026; o nosso hit, "Flávio Bolsonaro destruiu a Lava Jato…", veio quase todo de buscas como "bolsonaro acabou com a lava jato"). Por isso o `titulo_sugerido` é escrito como o que alguém digitaria no YouTube:

- **Nome completo** de quem fala ou de quem é o alvo, na grafia oficial ("Flávio Bolsonaro", não "Flávio"; "Renan Santos", não "Renan").
- **Tema concreto**: o caso, a lei, o escândalo, o número ("Lava Jato", "Banco Master", "tarifa do Trump"), nunca tema vago ("a política", "o sistema").
- **Prefira pergunta** quando o trecho responde a uma pergunta que as pessoas fazem: "Flávio Bolsonaro acabou com a Lava Jato?". A pergunta tem que ser respondida no trecho e não pode insinuar o que a fala não sustenta (o revisor reprova pergunta-insinuação, aceita a que o trecho responde).
- Continua valendo tudo o de baixo: fidelidade, nada de palavrão/ofensa, até ~70 chars.
- **Nunca especular sobre morte, violência, crime ou saúde de pessoa real** (02/11/2026), nem no título nem no `texto_thumb`, **mesmo que a fala especule**. Fato público dito no trecho (está preso, foi condenado) pode. Caso real: "Vorcaro vai ser solto ou assassinado?" virou "Vorcaro vai ser solto? Por que ele é uma bomba política". O revisor reprova; está no 03, no editor e no revisor.

- **Nunca apelido de pessoa real (06/11/2026)**, nem no título nem no `texto_thumb` (e por isso nem no Short), **mesmo que a fala use**: sempre o nome completo ("Carlos Bolsonaro", não "Carluxo"). Código: campo `apelidos` no `config/grafias.json` (Carluxo, Bananinha/Dudu Bananinha, Bozo), que o `_grafias.corrigir` troca pelo `nome` completo em qualquer caixa. Apelido fora da lista: o revisor reprova e o editor reescreve. Caso real: o Short "CARLUXO EM 2030?" virou "CARLOS BOLSONARO EM 2030?". **Exceção: "Lulinha"** (Fábio Luís Lula da Silva, forma `curto` oficial): pode, é a forma usada pela imprensa e buscada (decisão do Gu, 06/11/2026; está nos prompts do 03, editor e revisor).

Onde mora: `prompts/segmentacao.md` (critério 6 + schema), `_editor.SISTEMA` (reescrita) e o critério `titulo_fiel` do `11_revisor`. O Editor também recebe os termos de busca da semana (17_analytics).

## Postura

- Simpática ao Partido Missão, mas com **independência crítica**. Linha: direita liberal, anti-bolsonarista crítica.
- Títulos podem ser ousados/com gancho, **sem distorcer o que foi dito**. A fidelidade é o que protege o canal (e o partido) de virar fábrica de clickbait falso.
- **Nunca destacar palavrão nem termo que soe como ofensa a um grupo**, mesmo que esteja na fala — no título isso vira o assunto do vídeo e queima a monetização.
- Crédito à fonte sempre: logo MBL/Valete preservado no corte, URL da live na descrição (ver skill `youtube-compliance`).

## Texto público de cada bloco

| Campo | O que é | Regra |
|---|---|---|
| `titulo_sugerido` | título do YouTube | frase de até ~70 chars, gancho fiel à fala |
| `texto_thumb` | miniatura | 2-5 palavras de impacto, **distinto** do título; nunca usar o título na thumb (estoura e trunca) |
| `tema` | fallback do `texto_thumb` | 3-6 palavras |
| `cold_open` | 15-30s de maior impacto dentro do bloco | timestamps próprios, abre o vídeo antes da intro |
| `short` | o Short do bloco: até 3 min, ideal 30-90s | ideia completa (gancho → desenvolvimento → frase de impacto), `frase_final` literal |
| `parte` | `null` ou `{"n": 1, "total": 2}` | assunto de mais de 30 min dividido; título com "(Parte N)" |

Nomes próprios sempre na **grafia oficial** (`config/grafias.json`, ex.: Nikolas Ferreira, nunca "Nicolas"). Detalhes em `references/grafias.md`.

## Estrutura do vídeo final

```
[Cold open 15-30s] → [Intro 3s] → [Card de contexto 3s] → [Corte 3-30min] → [Outro 5s]
```

Cada parte soma "valor agregado" pro YouTube Partner Program, que pune *reused content* desde Jul/2025.

## Regra de produto da quarentena (resumo)

Quem decide é o **código**, a partir das checagens do revisor:

- Corte começa/termina no meio de frase → reajusta sozinho (o próximo ponto natural que servir) e refaz o bloco. Nunca vira quarentena por ponto de corte.
- Conteúdo ruim (tela compartilhada dominante ou corte sem sentido) → `descartado`. Não chama o Gu.
- Título reprovado → editor reescreve (máx. 2 vezes); reprovou nas 2 → `quarentena` com "decisão do Gu".
- **A thumb nunca derruba um corte** (02/11/2026). Texto da thumb que não bate com o título → o editor refaz a partir do título final. Rosto ruim → até 3 frames do corte, depois 3 da **live inteira**, depois 3 do **banco de rostos** do apresentador. Nada serviu (ou thumb manual reprovada) → `quarentena` com "thumb precisa de você". Nunca `descartado`.
- Tudo ok → `aprovado` (vira "Pronto para publicar").

**O Gu só é chamado em quarentena.** Nunca mexer em bloco `agendado`/`publicado`/`arquivado`.

## Onde está o detalhe

- `references/revisor-editor.md` — step 11 completo (entrada, checagens, loop do editor, colagem aplicada, custos, flags).
- `references/segmentacao-descricao.md` — prompt de segmentação (03) e gerador de descrições (08).
- `references/grafias.md` — grafias oficiais: onde entram e como acrescentar personagem.
- `references/curador.md` — agente Curador (13): fila, estoque, processamento, falhas, agendamento no Windows, **"já cortado" pelos canais de corte grandes** (prioridade pro que eles não cortaram: entrevistas e participações em outros canais sobre política).

Ao mexer em qualquer prompt de LLM: logue custo estimado e registre evento com o `agente` certo (skill `painel-eventos`).
