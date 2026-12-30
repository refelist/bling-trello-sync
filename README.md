# bling-trello-sync

Integração operacional entre o **Bling** (API v3) e as ferramentas internas da Refelist. O mesmo processo cobre **três frentes** independentes, ativáveis por configuração:

| Frente | Origem | Destino | Disparo |
|---|---|---|---|
| **Vendas** | Pedidos de venda + NFs | Cards no Trello | Webhook do Bling ou CLI |
| **Compras** | Pedidos de compra | Quadro Trello separado | Polling periódico (sem webhook no Bling) |
| **Financeiro** | Contas, borderôs, pedidos | Postgres (Power BI / Grafana) | Polling periódico ou CLI |

Duas contas Bling (**JH Shopping LTDA** e **JHS Shopping LTDA**) rodam como processos separados, cada um com o próprio SQLite operacional e o mesmo Postgres financeiro, separados pela coluna `empresa`.

## Visão geral da arquitetura

```
Bling (API + webhook)
        │
        ├─► vendas  ──► Trello (board de pedidos)
        ├─► compras ──► Trello (board de compras)   [COMPRAS_ATIVO]
        └─► financeiro ──► Postgres ──► Power BI / Grafana   [FINANCEIRO_ATIVO]
```

- **SQLite** (`DATABASE_PATH`): tokens OAuth do Bling, vínculo pedido→card, eventos de webhook e tickets OAuth.
- **Postgres** (`FINANCEIRO_DATABASE_URL`): base analítica compartilhada pelas duas empresas.
- **Servidor FastAPI** (`bling_trello_sync.main`): webhook, OAuth, rotas admin, loops de compras/financeiro.
- **CLI** (`bling_trello_sync.cli`): sincronização sob demanda, autorização local e utilitários.

As variáveis `TRELLO_*` são obrigatórias só para vendas/compras. Uma implantação só financeira pode deixá-las vazias.

## Instalação

```bash
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.lock                    # pins reprodutíveis (CI/produção)
# ou, para desenvolvimento: pip install -r requirements-dev.txt
cp .env.example .env                                # conta 1 (JH Shopping) — preencha os <segredos>
# Segunda conta Bling (outra empresa no mesmo Postgres):
# cp .env.example.segunda-empresa /caminho/da-copia-2/.env
```

Há dois exemplos versionados: `.env.example` (**JH Shopping LTDA**, host `refelist-bling`) e `.env.example.segunda-empresa` (**JHS Shopping LTDA**, host `refelist-bling2`). As duas compartilham o mesmo Postgres e mudam Client Id Bling, mapas de situação/lojas e `FINANCEIRO_EMPRESA`.

**Não versionar** `.env`, tokens, senhas nem dumps do banco. Segredos ficam só no servidor (ou no gerenciador de segredos da equipe).

## Configuração

### 1. Aplicativo no Bling

1. No Bling: **Central de Extensões → Área do Integrador → Criar aplicativo**.
2. Escopos conforme a frente usada:
   - Vendas: **Pedidos de Venda** e **Notas Fiscais** (NF marca o checklist de itens faturados).
   - Compras: pedidos de compra (e categorias, se for exibir no card).
   - Financeiro: **Finanças** (contas a pagar/receber, categorias, contas financeiras, formas de pagamento).
   - O módulo **Situações** nem sempre aparece na lista de escopos; sem ele, use `NOMES_SITUACOES` no `.env`.
3. Link de redirecionamento:
   - Produção (servidor): `https://seu-dominio/oauth/bling/callback` → `BLING_REDIRECT_URI`.
   - CLI local: o helper `autorizar` usa o fluxo local documentado em `oauth_local`.
4. Copie o **Client Id** e o **Client Secret** para o `.env`.

### 2. Credenciais do Trello (vendas e/ou compras)

- API key: https://trello.com/power-ups/admin → `TRELLO_API_KEY`
- Token autorizado com essa chave → `TRELLO_TOKEN`
- `TRELLO_BOARD_ID`: abra o board e acesse `https://trello.com/b/XXXX.json`, campo `id`
- Compras: `TRELLO_BOARD_ID_COMPRAS` e mapas `TRELLO_LIST_ID_*_COMPRA*`

### 3. Autorizar o Bling (uma vez por instância)

**CLI (desenvolvimento / primeira carga):**

```bash
python -m bling_trello_sync.cli autorizar
```

**Produção (servidor):** emita um ticket one-time e abra a URL no navegador (o `API_TOKEN` não vai na query string):

```bash
curl -s -X POST https://seu-dominio/oauth/bling/ticket \
  -H "Authorization: Bearer $API_TOKEN"
# abra o campo "autorizar" (?ticket=…) no navegador
```

Os tokens ficam no SQLite e são renovados automaticamente.

### 4. Mapear situações → listas (vendas)

```bash
python -m bling_trello_sync.cli listas-trello
python -m bling_trello_sync.cli modulos-bling
python -m bling_trello_sync.cli situacoes-bling <id_do_modulo>
python -m bling_trello_sync.cli situacoes-pedidos
```

Preencha `TRELLO_LIST_ID_POR_SITUACAO`. A chave pode ser o id **ou** o nome da situação; o valor, o id **ou** o nome da lista (acentos e maiúsculas não importam):

```json
{"6":"PEDIDO EM ABERTO","21":"PEDIDO EM ABERTO","9":"EM TRANSITO","12":"CANCELADOS"}
```

Situações fora do mapa usam `TRELLO_LIST_ID_PADRAO`. Se `situacoes-bling` retornar 403, use `situacoes-pedidos` e `NOMES_SITUACOES`.

### 5. Filtrar por loja (opcional)

```bash
python -m bling_trello_sync.cli lojas-bling
```

`LOJAS_IGNORADAS=123,456` exclui; `LOJAS_PERMITIDAS=789` restringe (tem prioridade).

## Uso — vendas (CLI)

Cada sincronização de venda:

1. busca pedidos alterados desde a última execução (ou o período informado);
2. cria o card na lista da situação, com checklist "Itens do pedido" (marca itens já faturados nas NFs; marcações manuais são preservadas);
3. comenta número e data de cada NF uma vez;
4. atualiza título, descrição, vencimento e lista se a situação mudou;
5. grava o ponto da execução no SQLite (um pedido nunca vira dois cards).

```bash
python -m bling_trello_sync.cli sincronizar
python -m bling_trello_sync.cli sincronizar --dias 7
python -m bling_trello_sync.cli sincronizar --desde "2026-01-01 00:00:00" --ate "2026-01-31 23:59:59"
python -m bling_trello_sync.cli sincronizar --data-inicial 2026-01-01 --data-final 2026-01-31
python -m bling_trello_sync.cli sincronizar --situacoes 6,9
python -m bling_trello_sync.cli sincronizar-pedido 12345678
```

Na primeira execução sem filtro, a janela padrão é de 30 dias. Se houver erro, o marcador de última sincronização **não** avança.

## Arquivamento de vendas sem atividade

Execute na pasta da instalação, com o `.env` da conta que acessa o quadro **Pedidos de Venda**:

```bash
python -m bling_trello_sync.arquivar
```

O padrão é **somente simulação**, com relatório JSON na saída: quadro, limite consultado na API, data de corte UTC, contagens e decisão por cartão. Não grave esse relatório no Git: ele contém nomes de clientes e links internos.

A regra considera todas as listas do quadro de vendas configurado em `TRELLO_BOARD_ID`, somente cartões abertos e última atividade (`dateLastActivity`) estritamente anterior a 90 dias. Títulos no padrão `Pedido <numero> - <cliente>` e no padrão legado `PV: <numero> <cliente> JH/JHS` são reconhecidos (incluindo variações de espaçamento). TIC TRENS e TRIVIA TRENS são preservados inclusive com variações de pontuação no sufixo S.A.; títulos desconhecidos, cliente ausente e datas inválidas também são preservados para revisão.

Depois de revisar o relatório, o operador pode arquivar usando o ID completo do quadro:

```bash
python -m bling_trello_sync.arquivar --executar --confirmar-quadro ID_COMPLETO_DO_QUADRO
```

A execução relê cada candidato antes de arquivar e revalida quadro, cliente, estado e atividade. Há uma pequena janela entre a releitura e o arquivamento: evite executar durante movimentações intensas. Falhas interrompem a rotina; cartões já arquivados não são desfeitos automaticamente. Nenhum cartão é excluído e nenhum vínculo pedido→cartão é removido do SQLite. Não há agendamento automático.

**Atenção:** a sincronização de vendas existente reabre cartões quando o pedido volta a ser processado (`closed=False`). Atualizações automáticas também contam como atividade do Trello; não é apenas atividade humana. Arquivados deixam de contar no limite de cartões visíveis, mas continuam no limite total do quadro.

## Modo servidor (produção)

O serviço FastAPI em `bling_trello_sync.main` expõe:

| Rota | Uso | Auth |
|---|---|---|
| `POST /webhooks/bling` | webhook de pedidos de venda | assinatura HMAC do Bling |
| `GET /healthz` | liveness | aberta |
| `GET /readyz` | readiness (SQLite + token Bling) | aberta |
| `GET /metrics` | contadores (HTTP 429 e erros do Bling) | aberta |
| `POST /oauth/bling/ticket` | ticket one-time para autorizar no navegador | `API_TOKEN` |
| `GET /oauth/bling/autorizar` | inicia OAuth do Bling | `?ticket=` (uso único, 5 min) |
| `GET /oauth/bling/callback` | retorno OAuth | `state` emitido por `/autorizar` |
| `GET /trello/listas` | listas do board | `API_TOKEN` |
| `POST /sincronizar/{pedido_id}` | sync manual de venda | `API_TOKEN` |
| `POST /sincronizar-compra/{pedido_id}` | sync manual de compra | `API_TOKEN` |

Os arquivos em `deploy/*.service` são **modelos**: edite `WorkingDirectory`, `EnvironmentFile` e `ExecStart` para a pasta real da instalação (no servidor JH/JHS hoje: `/root/bling-trello-sync` e `/root/bling-trello-sync-2`, ports 8000/8001). Os templates usam `/opt/...` só como exemplo — essa pasta **não** precisa existir.

```bash
# depois de ajustar os paths no unit:
sudo cp deploy/bling-trello-sync.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now bling-trello-sync
# segunda conta (outro diretório / porta):
sudo cp deploy/bling-trello-sync-jhs.service /etc/systemd/system/
sudo systemctl enable --now bling-trello-sync-jhs
```

### Implantação após a migração para Bluehost

A produção foi migrada do droplet DigitalOcean para uma VPS Bluehost. Verificação por SSH em **30/12/2026**:

| Instância | Diretório | Serviço systemd | Escuta interna |
|---|---|---|---|
| JH | `/root/bling-trello-sync` | `bling-trello.service` | `127.0.0.1:8000` |
| JHS | `/root/bling-trello-sync-2` | `bling-trello-2.service` | `127.0.0.1:8001` |

Ambos os serviços estavam ativos e `/healthz` respondeu HTTP 200 nas duas portas. O reverse proxy ativo é Caddy. Os exemplos de host nos arquivos `.env.example*` não comprovam o destino DNS atual; antes de alterar domínio ou callback OAuth, confira a configuração efetiva no servidor e no Bling.

A VPS não tinha Git disponível nessa verificação. Os 16 módulos Python operacionais de cada instância foram comparados com este repositório: não havia diferenças no conteúdo-fonte entre as duas instâncias nem mudanças operacionais ausentes no GitHub. A exceção é a nova rotina de arquivamento (módulo `arquivar.py` e extensão de `trello.py`), ainda não instalada nas pastas de produção nessa verificação. Essa comparação não inclui bancos, segredos, outros arquivos de implantação nem as instalações financeiras separadas.

Não substitua `.env`, tokens ou SQLite durante atualizações. Não use `git reset --hard` nem uma cópia integral sobre a instalação para reconciliar versões. Confira as diferenças, faça backup privado e atualize apenas os arquivos necessários; reinícios ou alterações nos serviços precisam ser planejados separadamente.

Ou manualmente: `uvicorn bling_trello_sync.main:app --host 127.0.0.1 --port 8000` (HTTPS via reverse proxy/Caddy).

No `.env`, defina `BLING_REDIRECT_URI=https://seu-dominio/oauth/bling/callback` e um `API_TOKEN` longo. Rotas admin aceitam só `Authorization: Bearer …` ou `X-API-Key` — **nunca** na query string.

O webhook valida `X-Bling-Signature-256` (HMAC-SHA256 do corpo com o client secret). `VERIFICAR_ASSINATURA_WEBHOOK=false` só para testes locais. A sync roda em background para responder ao Bling em até ~5s. O `eventId` é reservado atomicamente (`processing`) e só vira `done` após sucesso; falha ou pedido ignorado (filtro de loja) libera o claim para reenvio. Eventos `done` mais antigos que `EVENTOS_RETENCAO_DIAS` (padrão 30) são purgados no boot e nos loops.

## Pedidos de compra

Quadro Trello separado. Sem webhook no Bling: com `COMPRAS_ATIVO=true`, o serviço varre os últimos `COMPRAS_DIAS` a cada `COMPRAS_INTERVALO_MINUTOS`.

O card traz fornecedor, datas, total, categoria, frete por conta, itens e checklist (marcado quando a NF de entrada cobre a quantidade). Situações `0`–`3` mapeiam em `TRELLO_LIST_ID_POR_SITUACAO_COMPRA`. Observações e observações internas viram comentários distintos, republicados só quando o texto muda.

```bash
python -m bling_trello_sync.cli listas-trello-compras
python -m bling_trello_sync.cli sincronizar-compras --dias 30
python -m bling_trello_sync.cli sincronizar-compra 12345678
```

## Financeiro (Power BI / Grafana)

A coleta financeira roda **separada dos apps do Trello**: cada empresa tem um app próprio no Bling (só com os escopos financeiros), pasta, `.env`, SQLite de token e agenda systemd próprios. Assim, um problema de autorização, memória ou código num lado não derruba o outro.

| Empresa | Pasta | Agenda | Link de redirecionamento do app Bling |
|---|---|---|---|
| JH | `/root/bling-financeiro` | `bling-financeiro.timer` (hh:05) | `<base do BLING_REDIRECT_URI do app Trello>/financeiro/autorizado` |
| JHS | `/root/bling-financeiro-jhs` | `bling-financeiro-jhs.timer` (hh:35) | idem, com a base do app Trello da JHS |

Escopos do app financeiro: Contas a Pagar, Contas a Receber (com borderôs), Caixas e Bancos, Contas Contábeis, Categorias Receitas e Despesas, Formas de Pagamento, Contatos e Pedidos de Venda.

Instalação (idempotente; pede Client Id/Secret, conduz a autorização, instala a agenda, desliga `FINANCEIRO_ATIVO` no app Trello da mesma empresa e roda a primeira coleta):

```bash
cd /root/bling-trello-sync && bash deploy/instalar-financeiro.sh jh
cd /root/bling-trello-sync && bash deploy/instalar-financeiro.sh jhs
```

A página do link de redirecionamento responde "Not Found" de propósito: o instalador lê o retorno (`code` e `state`) no log de acesso do app Trello da mesma empresa, então quem autoriza pode estar em outro computador. Para voltar ao modo antigo: `systemctl disable --now bling-financeiro.timer` e `FINANCEIRO_ATIVO=true` no `.env` do app Trello. O `deploy/checkup.sh` confere a agenda, a última execução e se algum app Trello ainda coleta a mesma empresa.

Depois de separar, os escopos financeiros podem sair do app Trello (alterar escopos revoga as autorizações: autorize de novo pelo `POST /oauth/bling/ticket`). O app Trello continua precisando de Pedidos de Venda, Notas Fiscais, Pedidos de Compra, Situações, Categorias Receitas e Despesas e Contatos.

`FINANCEIRO_ATIVO=true` no FastAPI ainda funciona (loop em `main.py`), mas não use junto com a agenda da mesma empresa: a coleta se repetiria.

Coleta manual / backfill:

```bash
python -m bling_trello_sync.cli sincronizar-financeiro --dias 365
python -m bling_trello_sync.cli sincronizar-financeiro --data-inicial 2025-01-01 --data-final 2026-12-31
```

`FINANCEIRO_DATABASE_URL` aceita Postgres (`postgresql://…`, recomendado) ou SQLite. Cada instância grava com `FINANCEIRO_EMPRESA`; as duas contas Bling podem apontar para o mesmo banco.

Coletado: contas a receber/pagar, borderôs (com juros, desconto, acréscimo, tarifa e sequência de pagamento), pedidos de venda e dimensões (categoria, conta financeira, forma de pagamento, contato). Detalhe de conta só é relido quando situação, valor ou vencimento mudam (`--recarregar-tudo` força).

Para reduzir HTTP 429, a rotina incremental só varre janelas recentes: emissão (`FINANCEIRO_FILTROS_EMISSAO_DIAS`, 45), vencimento/pagamento (`FINANCEIRO_FILTROS_SECUNDARIOS_DIAS`, 45) e pedidos de venda (`FINANCEIRO_DIAS_PEDIDOS`, 14). Sem isso, cada hora relistava milhares de pedidos (ex.: ~8k GETs). Há também pausa mínima entre GETs (`BLING_INTERVALO_MINIMO_MS`) e `FINANCEIRO_ATRASO_INICIAL_SEGUNDOS` para não sincronizar JH e JHS no mesmo instante. `FINANCEIRO_FILTROS_COMPLETOS=true` ou `--recarregar-tudo` restaura o período completo (use sob demanda / semanal). O contador de 429 da corrida fica em `coleta_meta.bling_429`.

Tabelas: `conta_receber`, `conta_pagar`, `movimento_caixa`, `pedido_venda`, `categoria`, `conta_financeira`, `forma_pagamento`, `contato`, `coleta_meta`. Visões contrato: `vw_*_v1` (pinadas) e aliases curtos `vw_lancamento`, `vw_dre`, `vw_fluxo_caixa`, `vw_contas_em_aberto`, `vw_faturamento`, `vw_coleta_meta`. Semântica e changelog: [`docs/METRICAS.md`](docs/METRICAS.md).

**Semântica dos números (importante):**

| Visão / métrica | Significado |
|---|---|
| `vw_dre` / Receita · Despesas · Resultado | **Competência** dos títulos (valor do título; exclui cancelados situacao=5). Não é caixa. Inclui `categoria_grupo` (pai). |
| `vw_fluxo_caixa` / Saldo do caixa | **Caixa realizado** via borderôs: `valor_pago + juros + acréscimo − desconto − tarifa`. |
| `vw_faturamento` / Faturamento | Pedidos de venda pela data do pedido; **exclui** situação cancelado (id `12` no mapa JH/JHS). |
| `vw_contas_em_aberto` | Saldo em aberto hoje (independente do filtro de período nos painéis). |
| `vw_coleta_meta` | Última sincronização Bling→Postgres por empresa (status e erros). |

Índices em `(empresa, competência/vencimento/data)` aceleram os painéis. Após mudar visões, o `ESQUEMA_VERSAO` no `armazem` força a recriação uma vez. Golden queries (margem, saldo, em aberto, conciliação) rodam no CI em `tests/test_metricas_contrato.py`.

### Relatório Power BI

Projeto em `powerbi/` (PBIP: TMDL + PBIR). Capa com números principais e slides Visão Geral, DRE, Fluxo de Caixa, Faturamento, Contas a Pagar/Receber e Gastos e Receitas. Filtros **Empresa**, **Ano**, **Mês** e **Dia** sincronizados; botão **Limpar filtros**. No Desktop, Ctrl+clique nos botões. Mesmas visões do Grafana (`docs/METRICAS.md`).

1. Ative em *Arquivo > Opções > Recursos de visualização*: **PBIR** e **TMDL**; reinicie.
2. **Produção (recomendado):** instale o [On-premises Data Gateway](https://learn.microsoft.com/power-bi/connect-data/service-gateway-onprem) na rede do Postgres (ou VPN site-a-site) e publique o relatório no serviço Power BI apontando para o host interno/`localhost` do gateway — evita túnel SSH frágil.
3. **Dev local:** túnel SSH `ssh -N -L 5432:localhost:5432 root@<ip-do-servidor>` e abra `powerbi/Financeiro Bling.pbip` com parâmetros `Servidor` (`localhost:5432`) e `Banco` (`financeiro`); credenciais do usuário `powerbi` em *Transformar dados*.
4. Opcional: *Salvar como* `.pbix` para compartilhar.

DRE usa competência; fluxo de caixa usa a data do pagamento/recebimento efetivo.

### Painéis Grafana

Alternativa no navegador, no próprio servidor, com as mesmas visões:

1. Subdomínio DuckDNS (ex.: `refelist-bi`) apontando para o servidor.
2. `bash grafana/instalar.sh refelist-bi.duckdns.org` — instala Grafana, conecta com `powerbi`, carrega painéis, HTTPS via Caddy; senha admin em `/root/senha-grafana.txt`. Senha do Postgres fica em `/etc/grafana/financeiro.env` (`EnvironmentFile`); `sslmode` padrão `prefer` (override `GRAFANA_PG_SSLMODE`).
3. Cadastre usuários **Viewer** em *Administração > Usuários*.

Painéis gerados por `grafana/gerar_paineis.py`; após alterar o script, rode-o, faça commit dos JSON em `grafana/paineis/` e rode `instalar.sh` de novo.

A Visão Geral usa timezone `America/Sao_Paulo`, refresh a cada 15 min, 6 cartões hero com Δ vs período anterior, bloco de **conciliação** (faturamento × receita DRE × entradas de caixa), indicador de horas desde a última coleta (amarelo ≥3h / vermelho ≥6h) e alertas em `grafana/alertas/financeiro.yaml` (coleta > 6h; HTTP 429 na última corrida).

Auditoria estrutural dos 7 dashboards (sem plugin Assistant):

```bash
export GRAFANA_URL=https://jh-bi.duckdns.org
export GRAFANA_TOKEN=<service-account-token>
python grafana/auditar_paineis.py
```

## Backup

O SQLite operacional usa `PRAGMA journal_mode=WAL`. O Postgres financeiro alimenta os painéis.

```bash
sudo bash deploy/backup.sh /var/backups/bling
```

O script gera dump SQLite de cada instância e `pg_dump -Fc` do banco `financeiro`. Guarde fora do servidor. Restaurar Postgres: `pg_restore -d financeiro arquivo.dump`. No SQLite, pare o serviço e substitua o `.db` (e `-wal`/`-shm` se existirem).

## Desenvolvimento e CI

```bash
pip install -r requirements-dev.txt
pytest --cov=bling_trello_sync --cov-fail-under=70
ruff check .
```

O workflow [`.github/workflows/ci.yml`](.github/workflows/ci.yml) roda em push/PR com Python **3.10** e **3.12**: `ruff check` + `pytest` com cobertura mínima de 70%. Dependências de runtime vêm de `requirements.lock`.

### Convenções de repositório

- Commits pequenos e descritivos (inglês imperativo no título, corpo explicando o *porquê*).
- Não versionar `.env`, credenciais, `.coverage` nem artefatos locais.
- Preferir PR revisável por frente (segurança, sync, financeiro, BI) em vez de misturar tudo.
- Após deploy: conferir `/healthz`, `/readyz`, um webhook de teste, um card Trello e um painel Grafana/Power BI.
- Check-up geral do servidor (apps, Grafana, banco, memória; não mostra senhas): `bash deploy/checkup.sh [dominio-do-grafana]`.
