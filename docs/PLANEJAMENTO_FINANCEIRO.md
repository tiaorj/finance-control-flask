# Planejamento Financeiro

## Competência e caixa

| Conceito | Campo |
| --- | --- |
| Competência | `MesReferencia` e `AnoReferencia`, preservados ao editar vencimento ou liquidar |
| Vencimento da despesa | `FIN_Lancamentos.DataVencimento` |
| Pagamento efetivo | `FIN_Lancamentos.DataPagamento` |
| Recebimento previsto | `FIN_Rendas.DataRecebimento` |
| Recebimento efetivo | `FIN_Rendas.DataRecebimentoEfetivo` |

O cadastro usa o mês da data prevista como competência inicial. Uma baixa antecipada muda o caixa da data efetiva e deixa a obrigação na competência original. O valor efetivo e a estimativa são independentes. Uma alteração de carteira reverte a movimentação anterior e aplica a nova na mesma transação. Reabrir ou excluir reverte o valor real registrado. Uma nova baixa com data em branco usa o dia de São Paulo. Uma edição sem data mantém a data registrada, inclusive quando está vazia em um registro legado.

O status **Parcial** mantém em aberto a diferença positiva entre a estimativa e o total pago. Para fechar por um valor negociado, escolha **Pago**. Uma receita nova recebida abaixo do previsto mantém o restante pendente. O sistema guarda um valor efetivo acumulado, uma carteira e uma data efetiva por obrigação. Uma nova parcial ou a quitação do restante atualiza esse total. Para rastrear recebimentos ou pagamentos efetivamente feitos em datas ou carteiras diferentes, cadastre cada parte como um lançamento separado.

Datas efetivas legadas permanecem nulas. Valores já liquidados continuam no saldo e nos indicadores por competência. O gráfico diário usa as datas efetivas conhecidas. Em um estorno legado sem data, a competência identifica o período que o motor anterior movimentava. Receitas legadas com valor real positivo são tratadas como concluídas enquanto não tiverem data efetiva registrada.

## Projeção e reserva

- O saldo de partida é a soma das carteiras ativas do usuário. Sem carteira ativa, usa-se a última posição declarada do caixa disponível até hoje. A posição bancária e as carteiras são fontes alternativas do mesmo caixa.
- A visão família usa as obrigações e receitas dos membros autorizados pelo workspace e a posição de caixa e a reserva do usuário consultante, como no painel existente.
- Os horizontes são de 30, 60 e 90 dias, 6 e 12 meses ou até uma data personalizada entre hoje e cinco anos. Despesas vencidas cadastradas entram no primeiro dia da projeção. Receitas vencidas de competências anteriores ficam de fora da projeção original e só entram quando incluídas no cenário simulado. Regras são expandidas do mês atual em diante. Ocorrências já materializadas, quitadas ou ignoradas evitam duplicidade. Encerramentos, intervalos e limites de parcelas são respeitados.
- O gráfico e a tabela carregam o mesmo saldo de um dia para o outro, inclusive no vermelho. O mínimo inclui o saldo disponível de hoje antes das pendências. A situação mensal usa o mínimo do mês. O saldo diário é apurado após as entradas e saídas do dia.
- A margem de segurança subtrai a reserva do menor saldo. O disponível para gastar é essa margem limitada a zero quando o saldo já está abaixo da reserva. O comprometimento é a despesa projetada dividida pela receita projetada no horizonte. Sem entrada prevista, o percentual fica indisponível.
- Simulações são temporárias. O ajuste de salário é uma diferença mensal ou pontual sobre a receita prevista. Redução de despesas entra como abatimento na data selecionada. A reserva é a única preferência persistida pelo planejamento.
- O histórico anterior à implantação pode ter posições de caixa inconsistentes. As migrations mantêm os números originais. Uma conciliação pode corrigir a posição bancária ou de carteira quando houver extrato suficiente.

## Conferência do saldo previsto

No mês corrente, o saldo previsto dos dashboards usa o saldo bancário atual mais as receitas restantes da competência menos as despesas restantes da mesma competência. O gráfico de caixa e o planejamento acumulado usam datas dos eventos. Por isso, o fechamento projetado pode diferir do saldo previsto mensal. A seleção de meses futuros no financeiro continua usando o fluxo acumulado desde hoje.

O planejamento mostra as pendências antigas e deixa a inclusão de receitas atrasadas desligada por padrão. Uma receita de competência anterior com data prevista ainda válida entra na data reprogramada. Despesas antigas vencidas entram no risco na data de corte. Uma receita antiga baixada, ou uma despesa quitada antecipadamente, já está refletida no saldo de partida e não entra novamente como pendência. Datas efetivas históricas nulas ficam sem data.

Em **Ver composição**, confira valor, origem, competência, data usada e saldo acumulado de cada evento. Uma ocorrência virtual é suprimida quando já existe um lançamento para o mesmo usuário, regra e competência, ou quando a ocorrência foi ignorada. Pendências materializadas com mesmo vínculo, competência, data, valor e descrição entram uma vez no cálculo. Divergências entre registros com descrição, valor ou data diferentes ficam disponíveis para conferência, sem alterações no banco.

### Diagnósticos de leitura

- Em uma cópia já migrada do SQL Server, informe `@UsuarioId`, `@Mes`, `@Ano` e `@DataCorte` no arquivo `sql/diagnosticos/diagnostico_saldo_previsto.sql`. Defina `@VisaoFamilia = 1` para incluir membros autorizados. A consulta mostra fontes do saldo, registros efetivos e pendências reais e virtuais em colunas JSON, além de comparar a regra atual com o modelo anterior.
- Em uma cópia no SQL Server LocalDB, execute o diagnóstico Python abaixo. Ele chama o mesmo motor usado pela aplicação e usa uma conexão somente leitura. Acrescente `--familia` para a visão compartilhada.

```powershell
python -m commands.diagnostico_saldo_previsto --banco financeiro_testes --usuario 1 --mes 12 --ano 2026 --data-corte 2026-12-17
```

A data de corte interpreta a posição disponível na cópia consultada. Para reproduzir um saldo de outra data, use um snapshot correspondente. As carteiras guardam o saldo atual. Os diagnósticos não reconstroem um extrato retroativo.

## SQL Server e ordem de aplicação

Em uma cópia de homologação do esquema em uso, confirme as tabelas financeiras base, incluindo `FIN_RendaRecorrenteOcorrencias`, e as migrações de workspaces, assinaturas e despesas recorrentes. O repositório pressupõe o esquema financeiro legado.

1. Confirme `sql/20260509_create_fin_assinaturas.sql`, `sql/20260510_create_fin_assinatura_lancamentos.sql`, `sql/20260522_create_fin_lancamentos_recorrentes.sql` e `sql/updates/20260602_fin_lancamentos_parcelas.sql`.
2. Execute `sql/updates/20261217_fin_datas_efetivas.sql`.
3. Execute `sql/updates/20261217_fin_planejamento.sql`.
4. Após validar o banco de homologação, inicie a versão nova da aplicação nesse ambiente.

Os scripts são idempotentes e transacionais. A primeira migration adiciona as datas e permite preservar a marca de ocorrência ignorada ao excluir uma renda recorrente. A segunda cria a preferência de reserva por usuário. Nenhuma delas recalcula saldos ou preenche datas históricas.

## Validação local

Use apenas credenciais e dados de teste. Os testes de integração em memória executam a lógica das rotas sem acesso ao banco configurado. O teste opcional do LocalDB usa autenticação do Windows e um banco descartável gerado para cada execução.

```powershell
$env:FLASK_SECRET_KEY = 'chave-local-de-teste'
$env:DB_SERVER = '127.0.0.1'
$env:DB_DATABASE = 'financeiro_testes'
$env:DB_USERNAME = 'teste'
$env:DB_PASSWORD = 'teste'
$env:ENABLE_SCHEDULER = 'false'
python -m unittest discover -s tests
$arquivos = Get-ChildItem tests -Filter '*.test.cjs' | Select-Object -ExpandProperty FullName
node --test $arquivos

# Opcional. Exige MSSQLLocalDB e ODBC Driver 17 no Windows.
python -m tests.sqlserver_financeiro
```

Para validar na interface, aponte as variáveis para uma cópia local do esquema legado e aplique as migrations na ordem acima. Use `SESSION_COOKIE_SECURE=false` apenas para execução HTTP local e inicie com `flask --app app run`.

1. Cadastre uma despesa com vencimento no mês seguinte, dê baixa com a data atual e confira o saldo e o fluxo do mês atual. Avance para o mês seguinte e verifique que ela permanece na competência já quitada.
2. Repita a baixa, altere o valor e a carteira, depois reabra a obrigação. Confira cada alteração contra os saldos das carteiras. Para receita, faça o mesmo e compare o estorno com o valor recebido.
3. Abra **Planejamento Financeiro**, teste cada horizonte, salve uma reserva e compare um cenário temporário. Confira o menor saldo em dias anteriores ao salário e o transporte para o mês seguinte.
4. Use dois usuários e compare as visões individual e família, com e sem vínculo ativo no mesmo workspace.

O cenário automatizado em `tests/test_planejamento_financeiro.py` verifica três fechamentos mensais e o efeito de um gasto temporário. Os valores do cenário ficam na fixture de teste.

## Rollback

- Antes de habilitar as gravações da versão nova, mantenha backup verificado e registre o ponto de restauração. Se houver falha antes de novas movimentações, reverta a versão da aplicação e conserve os campos e a tabela adicionados.
- Se já houve movimentações, pause baixas, recebimentos, estornos e ajustes de saldo durante a reversão. Preserve os dados e reconcilie as datas efetivas, os pagamentos parciais e os saldos com o backup e os extratos antes de reabrir os fluxos de gravação. O código anterior pode estornar pela competência e desconhece as parciais registradas pela versão nova.
- Prefira corrigir e reaplicar a versão corrigida quando for necessário preservar movimentações novas. Uma restauração de backup só deve ocorrer com o tratamento das movimentações posteriores já definido.
