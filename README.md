# LinkFlow

Serviço local para capturar links, classificá-los sem rede e fazer a triagem pelo Telegram. O worker e a API compartilham a captura no PostgreSQL. O fluxo diário não depende de Gemini, scraping nem Obsidian.

## Grade de desenvolvimento

| Etapa | Entrega | Depende de | Critério de aceite |
| --- | --- | --- | --- |
| **0.1 · Configuração** | `.gitignore`, `.env.example` e `pyproject.toml` | — | Dependências instaláveis; `.env` e artefatos locais ignorados; variáveis do Telegram apenas reservadas. |
| **0.2 · Banco local** | `docker-compose.yml` só com PostgreSQL | 0.1 | Banco acessível apenas via loopback no host e dados persistidos em volume. |
| **0.3 · Esquema inicial** | Alembic e tabela `links` | 0.2 | Migração aplica em banco vazio; tabela tem UUID, URL única, domínio, status inicial `inbox` e data de captura. |
| **0.4 · Saúde da API** | FastAPI com `GET /health` | 0.2 | Consulta real ao banco: HTTP `200` com PostgreSQL disponível e `503` quando indisponível. |
| **1 · Captura pela API** | `POST /links` e `GET /links` | 0.3, 0.4 | URLs inválidas não são gravadas; capturas equivalentes não duplicam registros, mesmo em paralelo. |
| **2 · Captura pelo Telegram** | Long polling no grupo e tópico `Inbox` autorizados | 1 | Bot confirma `salvo` ou `já cadastrado` e não avança o offset de uma mensagem válida até concluir todas as gravações. |
| **3 · Triagem diária** | Classificação local, botões, tópicos opcionais e `systemd --user` | 2 | Tipo e status persistem no banco; sem destino configurado o cartão fica no Inbox. |
| **4 · Enriquecimento** | Fila, metadados HTML e sugestão opcional do Gemini | 3 | Captura não espera pela rede; falhas são inspecionáveis e a triagem permanece intacta. |
| **5 · Exportação manual** | Markdown com frontmatter YAML para o Obsidian | 3 | Exportar duas vezes preserva uma única nota, inclusive depois de edições manuais. |

## Rodar localmente

Pré-requisitos: Python 3.12+ com `venv` e `pip`, Docker com Compose v2 e `curl` para testar. Rode os comandos a partir da raiz do repositório.

```bash
test -e .env || cp .env.example .env
# Edite .env e substitua a senha de exemplo antes de iniciar o banco.
docker compose up -d --wait postgres

python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .

alembic upgrade head
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Se a porta `5432` já estiver ocupada, altere `POSTGRES_PORT` no `.env`. A senha em `.env` é usada na criação do banco; mudar o arquivo depois não troca a senha de um volume já inicializado.

**No NixOS:** se o `greenlet` não carregar por falta de `libstdc++.so.6`, use o `shell.nix` da raiz. Ele fornece a biblioteca ao ambiente virtual, sem alterar o sistema. Com `.venv` criada e PostgreSQL iniciado:

```bash
nix-shell --run '.venv/bin/alembic upgrade head && .venv/bin/python -m app.bot'
```

Para rodar só a API no NixOS, use `nix-shell --run '.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000'`.

## Validar a base

Com a API rodando, execute em outro terminal (ative a `.venv` para usar o Alembic):

```bash
alembic current                    # deve mostrar 0004 (head)
alembic check                      # sem diferenças entre a migração e o modelo
curl -i http://127.0.0.1:8000/health # 200: banco disponível
docker compose stop postgres
curl -i http://127.0.0.1:8000/health # 503: banco indisponível
docker compose up -d --wait postgres
curl -i http://127.0.0.1:8000/health # 200 novamente, sem reiniciar a API
```

O `/health` executa `SELECT 1` com limite de três segundos. Ele verifica a conexão e não substitui `alembic current` para checar a versão da tabela.

## Capturar e listar links

```bash
curl -i http://127.0.0.1:8000/links \
  -H 'Content-Type: application/json' \
  -d '{"url":"https://EXAMPLE.com:443/artigo?id=42&utm_source=teste#intro"}'

curl -i http://127.0.0.1:8000/links \
  -H 'Content-Type: application/json' \
  -d '{"url":"https://example.com/artigo?id=42#intro"}'

curl 'http://127.0.0.1:8000/links?limit=10&offset=0'
```

- `POST /links` retorna `201` na primeira captura e `200` com o mesmo registro se a URL já estiver cadastrada. O registro contém `id`, `url`, `domain`, `link_type`, `status`, `created_at` e `updated_at`. Uma URL inválida retorna `422` e não é gravada.
- `GET /links` retorna uma lista do mais recente para o mais antigo. `limit` é `50` por padrão (máximo `100`) e `offset` começa em `0`.
- A captura não acessa o destino. Aceita URLs HTTP(S) sem usuário ou senha, normaliza host e porta padrão e remove os parâmetros de rastreio conhecidos `utm_source`, `utm_medium`, `utm_campaign`, `utm_term`, `utm_content` e `utm_id`. Preserva caminhos, fragmentos e a ordem e a codificação dos demais parâmetros. Se detectar parâmetros comuns de assinatura ou token, mantém a consulta inteira. A URL normalizada tem limite de 2.048 bytes.

## Rodar o bot do Telegram

No `.env` da raiz, preencha `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` e `TELEGRAM_INBOX_TOPIC_ID`. Use `1` quando o Inbox for o tópico **General**, mesmo se estiver renomeado. O bot precisa participar do grupo e poder ler mensagens comuns (modo de privacidade desativado no `@BotFather`). Não use webhook ou outro consumidor de `getUpdates` para o mesmo bot.

No Linux, rode da raiz do repositório, com o ambiente virtual ativo:

```bash
python -m pip install -e .
docker compose up -d --wait postgres
alembic upgrade head
python -m app.bot
```

O worker roda separado da API e pode ser encerrado com `Ctrl+C`. Cada link gera um cartão com o tipo, o status e os botões **📌 Para ler** e **✅ Lido**. Se houver vários links, grava todos em ordem, um por transação, antes de enviar os cartões. Se o banco falhar no meio, tenta a mensagem de novo sem duplicar links. Se apenas o envio falhar, registra o erro e continua.

O tipo é definido sem abrir o link. Repositórios, cursos, documentação e sites de estudo como `zerouni.study` ficam em `tecnico`. Sites de vagas e caminhos de carreira ficam em `vaga`. Plataformas de livros ficam em `livro` quando a URL não dá uma pista técnica. A regra para lojas como Amazon é uma aproximação: só pelo domínio não dá para confirmar se é um livro nem se ele é de fantasia. Notícias, mídias sociais e links sem regra ficam em `outro`. A migração `0003` atualiza só o tipo dos links existentes, preservando URLs, status e `updated_at`.

### Destinos opcionais e triagem

| Variável no `.env` | Tipos encaminhados |
| --- | --- |
| `TELEGRAM_TOPIC_VAGAS_ID` | `vaga` |
| `TELEGRAM_TOPIC_TECNICO_ID` | `tecnico` |
| `TELEGRAM_TOPIC_LIVROS_ID` | `livro` (tópico Livros ou Literatura) |
| `TELEGRAM_TOPIC_DIVERSOS_ID` | `outro` |

Sem destino configurado, o cartão é uma resposta no Inbox. Se o destino estiver configurado, o cartão é enviado ao tópico indicado no mesmo grupo. Mensagens comuns fora do Inbox continuam ignoradas; os botões dos cartões podem ser acionados por membros do grupo autorizado em qualquer tópico. Cliques repetidos no mesmo estado não alteram `updated_at`.

Para validar no grupo real, envie uma URL nova do GitHub no Inbox e confira `salvo`, o tipo e os dois botões. Clique em **Para ler**, depois em **Lido** e confira o cartão e `GET /links`. Reinicie o worker e confirme que o estado foi preservado. Com um destino configurado, envie um link desse tipo; confirme que o cartão chegou lá e que um tipo sem destino continua no Inbox.

### Iniciar com `systemd --user`

Suba o PostgreSQL com `docker compose up -d --wait postgres` e aplique `alembic upgrade head` antes de habilitar o serviço. O Compose usa `restart: unless-stopped` para o banco; o worker retenta a gravação se o banco estiver temporariamente fora do ar. Encerre qualquer worker manual antes de iniciar a unidade.

Os arquivos abaixo assumem o projeto em `~/Codigos/linkflow`. Se o caminho for diferente, ajuste `WorkingDirectory` e `ExecStart` na cópia instalada.

```bash
install -Dm644 deploy/systemd/linkflow-bot.service ~/.config/systemd/user/linkflow-bot.service
# Só no NixOS, use a biblioteca C++ que o shell.nix fornece:
install -Dm644 deploy/systemd/nixos.conf ~/.config/systemd/user/linkflow-bot.service.d/nixos.conf
systemctl --user daemon-reload
systemctl --user enable --now linkflow-bot.service
journalctl --user -u linkflow-bot.service -f
```

Os logs registram eventos de captura, tipo, mudança de status e falhas com IDs e códigos, sem exibir o token ou a URL. No NixOS, a unidade e o override também podem ser declarados no Home Manager depois de validados.

## Enriquecer links (opcional)

Atualize as dependências e aplique a migração `0004` antes de reiniciar o bot ou a API com o código novo. A captura marca novos registros como `pending` na mesma gravação, sem acessar o destino. A migração deixa os links antigos em `not_queued`: nada do acervo anterior é enviado à fila automaticamente.

```bash
python -m pip install -e .
alembic upgrade head
curl 'http://127.0.0.1:8000/links?enrichment_status=pending'
# Copie o UUID de um link público que você quer testar:
python -m app.enrichment --link UUID
```

No NixOS, rode esses comandos dentro de `nix-shell`. `--link UUID` enfileira ou reprocessa só aquele registro e faz uma tentativa; `--once` processa até um item já disponível; `--run` inicia o consumo contínuo. O worker não é iniciado automaticamente pelo serviço do Telegram. A fila recupera reservas com mais de oito minutos. O estado `failed_retryable` indica nova tentativa programada; após três tentativas, ou em erro não recuperável, vai para `failed_permanent`. Use `--link UUID` para tentar explicitamente de novo.

A extração aceita HTML público pelas portas 80/443, sem proxy, sem credenciais ou parâmetros comuns de autenticação, e com no máximo cinco redirecionamentos, 15 segundos e 1,5 MB por página. Cada conexão usa um IP previamente validado, mantendo a verificação TLS do nome original. Não são baixados scripts, imagens ou outros recursos da página.

**Gemini:** teste primeiro sem IA. Depois, se quiser enviar uma pequena amostra, configure `GEMINI_ENABLED=true`, `GEMINI_API_KEY` e `GEMINI_MODEL` (o identificador de um modelo disponível na sua conta, sem `models/`) no `.env` local. O worker omite endereços e outros dados sensíveis reconhecíveis e não envia conteúdo de uma página se a URL original ou algum salto tiver query. Sem chave/modelo, com cota esgotada ou resposta inválida, título e descrição continuam disponíveis.

Na sugestão do Gemini, vagas e páginas de carreira têm prioridade sobre o assunto da vaga. Tecnologia, cursos, livros técnicos e materiais de estudo ficam em `tecnico`. `livro` é reservado a fantasia, ficção e derivados não técnicos; outros casos, ou trechos sem evidência suficiente, recebem `outro`.

`GET /links` expõe os estados da fila, metadados e a sugestão separada. `enriched_at` é a data do último enriquecimento concluído; `updated_at` continua reservado para triagem. Nenhuma sugestão altera `link_type`, o status de leitura ou cartões já enviados ao Telegram.

## Exportar manualmente para o Obsidian

Configure `OBSIDIAN_VAULT_PATH` no `.env` com o caminho absoluto de um cofre existente. Comece com um cofre de teste. Essa configuração não é necessária para iniciar a API ou o bot, e nada é exportado automaticamente.

Com a API local rodando, escolha o UUID em `GET /links`:

```bash
curl -i -X POST http://127.0.0.1:8000/links/UUID/export-obsidian
```

- `201`: nota criada em `0-Inbox/Links/<uuid>.md`, com frontmatter YAML. Sem título, usa o domínio.
- `200` com `exported: false` e `reason: "already_exists"`: a nota existente não foi modificada.
- `404`: UUID válido, mas o link não existe. `503`: cofre não configurado, inacessível ou destino inseguro. `500`: o sistema de arquivos não permitiu a escrita segura.

A publicação é atômica e não sobrescreve arquivos, mesmo com duas exportações simultâneas. O destino precisa aceitar hard links locais; o exportador recusa redirecionamentos por links simbólicos. Esta versão não altera o registro no banco, não inclui botão no Telegram e não executa comandos Git no cofre.

## Rodar os testes

```bash
python -m pip install -e '.[test]'
python -m pytest
```

Para incluir os testes de integração, use um PostgreSQL separado na porta `55432` (ou escolha outra porta livre). Execute o bloco abaixo na raiz do repositório, com a `.venv` ativa. Ao sair, o bloco remove o volume do projeto de teste `linkflow-api-test`.

```bash
(
  set -e
  export POSTGRES_HOST=127.0.0.1 POSTGRES_PORT=55432
  export POSTGRES_DB=linkflow_test POSTGRES_USER=linkflow
  export POSTGRES_PASSWORD=senha-local-de-teste LINKFLOW_TEST_POSTGRES=1

  docker compose --env-file .env.example -p linkflow-api-test up -d --wait postgres
  trap 'docker compose --env-file .env.example -p linkflow-api-test down --volumes' EXIT
  alembic upgrade head
  python -m pytest
)
```
