# Controle Financeiro

Aplicação web em Python, Flask e SQL Server para organização de receitas, despesas, categorias, carteiras, metas e períodos financeiros. A área restrita utiliza autenticação de usuários e mantém o banco SQL Server existente.

## Publicação independente

Domínio de produção: `https://financeiro.directti.dev.br`

A aplicação não depende do site institucional para autenticação, rotas ou execução. O entrypoint WSGI é `app:app` e os arquivos públicos ficam em `static/`.

## Variáveis obrigatórias

Configure os valores reais somente no ambiente da plataforma, sem versionar segredos:

- `APP_URL`
- `FLASK_SECRET_KEY`
- `FLASK_ENV=production`
- `FLASK_DEBUG=false`
- `DB_SERVER`
- `DB_DATABASE`
- `DB_USERNAME`
- `DB_PASSWORD`
- `DB_BACKEND` (`pyodbc` quando o driver ODBC estiver disponível)
- `DB_DRIVER`
- `DB_ENCRYPT`
- `DB_TRUST_SERVER_CERTIFICATE`

As variáveis de e-mail são necessárias apenas para os recursos que enviam mensagens. Consulte `.env.example` para placeholders sem segredos.

## Instalação e inicialização

```bash
python -m pip install -r requirements.txt
gunicorn --bind 0.0.0.0:${PORT:-8000} app:app
```

O `Dockerfile` existente usa Gunicorn e aceita a porta fornecida pela plataforma.

## Lembretes diários da Agenda

1. Antes da implantação, pause o job anterior. Confira se `sql/20260522_create_app_notificacao_logs.sql` já foi aplicado e execute `sql/20261217_agenda_alertas.sql` no SQL Server. O script é idempotente e preserva os envios registrados no dia da implantação.
2. Configure `APP_URL` com a URL pública e preencha as variáveis `MAIL_*` do `.env.example`. O destinatário é `Usuarios.Email`. Se estiver vazio, o sistema aceita um login em formato de e-mail.
3. Deixe `ENABLE_SCHEDULER=false` nos processos web quando houver múltiplos workers. Ative `ENABLE_SCHEDULER=true` somente em uma instância com um worker, sem preload. Defina `AGENDA_ALERT_HOUR` de 0 a 23 (padrão 8, horário de São Paulo). Alternativamente, mantenha o scheduler desativado e agende externamente `flask --app app enviar-resumo-diario` para todos os usuários.
4. Em **Agenda → Enviar resumo agora**, o usuário pode testar o envio mesmo sem pendências. Esse envio conta como o resumo do dia. O agendamento só envia se houver pendências de hoje, amanhã ou em atraso.

A chave de `APP_AgendaAlertas` é o par usuário e dia local. Uma rejeição SMTP confirmada libera a reserva. Uma interrupção ou resposta inconclusiva mantém a reserva em `reservado` ou `incerto`. Confira os logs do provedor antes de qualquer intervenção manual. O aceite SMTP não garante entrega na caixa de entrada.

## Domínio e proxy HTTPS

Aponte o DNS de `financeiro.directti.dev.br` para a plataforma de hospedagem, habilite TLS e encaminhe `X-Forwarded-For`, `X-Forwarded-Proto` e `X-Forwarded-Host` a partir de um proxy confiável. A aplicação usa `ProxyFix` para reconhecer esses cabeçalhos.

O endpoint `GET /health` retorna `{"status":"ok"}` sem acessar o banco e pode ser usado como health check.
