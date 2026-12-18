# Cartões de crédito e faturas

A F4 preserva o controle por despesa recorrente. Cada cartão usa uma recorrência própria, nova ou vinculada após prévia e confirmação. Os lançamentos, valores, vencimentos e baixas existentes permanecem no histórico. A associação usa identificadores da recorrência, da ocorrência ou da seleção explícita do titular.

## Cálculos

| Valor | Regra |
| --- | --- |
| Fatura sem valor oficial | Maior valor entre a estimativa vigente e o subtotal já incluído, somado ao subtotal adicional e aos créditos aplicáveis, com piso de zero |
| Fatura oficial | Valor informado pelo titular. A composição mantém a estimativa original e mostra a diferença em reais e percentual |
| Saldo a pagar | Total da fatura menos o pagamento acumulado, com piso de zero. Uma baixa integral anterior à F4 continua quitada mesmo se realizada com desconto |
| Saldo sem detalhamento | Parte do total que excede a soma líquida dos componentes |
| Limite comprometido conhecido | Componentes líquidos ainda em aberto, descontados os pagamentos conhecidos da fatura, limitados ao saldo de cada obrigação |
| Limite disponível estimado | Limite total menos o comprometido conhecido, com piso de zero |
| Limite disponível informado | Valor estático registrado pelo titular para a data indicada. Pode divergir do cálculo quando faltam compras ou a referência está desatualizada |

A fatura é a despesa da F1. Na projeção da F2, ela substitui a ocorrência recorrente materializada ou virtual. Compras, parcelas e ajustes aparecem no detalhamento da fatura. Se houver mais de um candidato sem vínculo inequívoco, use a associação manual. Os demais registros permanecem no fluxo para conferência. Uma ocorrência ignorada continua fora da projeção até intervenção do titular.

Uma nova compra é adicional por padrão. Marque **Já incluída na estimativa** quando a compra fizer parte do total que já foi orçado. No exemplo de homologação, a estimativa de R$ 4.000,00 com R$ 2.300,00 em compras incluídas mantém R$ 4.000,00. Uma compra adicional de R$ 587,84 eleva a fatura para R$ 4.587,84. Após informar o valor oficial de R$ 4.350,00, o fluxo passa a considerar R$ 4.350,00. Uma baixa integral reduz a obrigação a zero e movimenta apenas R$ 4.350,00 na carteira.

A competência vem do mês de vencimento. O fechamento em dia igual ou posterior ao dia nominal de vencimento fica no mês anterior. Em meses curtos, aplicam-se os limites do calendário para manter as datas em ordem. Os ciclos futuros ficam a confirmar. A comparação apresenta as duas possibilidades quando a data está até dois dias do fechamento e ambas ainda são plausíveis. O processamento da instituição determina a data efetiva. Uma compra no crédito à vista gera uma parcela com saída no vencimento da fatura.

O comparador usa o limite informado e sua data, quando disponível. A classificação também considera o menor saldo e a reserva da F2. A opção de cartão é facultativa no simulador da F3. A opção explícita de compra incluída consome apenas a folga da estimativa ou do total oficial que o fluxo já considera. Salvar uma simulação grava somente seu documento F3.

## Operações e limites

- O titular pode vincular, editar, ativar ou desativar seus cartões. Desativar um cartão impede novas compras e propostas de crédito com ele. A recorrência e as obrigações existentes continuam disponíveis para liquidação.
- A visão familiar usa a visibilidade já definida no Financeiro. As alterações e a baixa exigem o titular. A F3 oferece apenas cartões ativos do usuário autenticado, inclusive quando a simulação usa a visão familiar.
- Para um parcelamento iniciado, informe a quantidade total, o número da primeira parcela que deseja registrar e a competência correspondente. O cronograma registra essa parcela e as seguintes. Parcelas anteriores seguem no histórico do Financeiro.
- Uma compra pode ter parcelas futuras editadas ou canceladas em faturas abertas. Para valores já faturados, registre o crédito em uma fatura aberta e selecione a compra para limitar o estorno ao valor registrado. Confira o total oficial após conciliar com a instituição. Se houver crédito acima do total da fatura, registre a parcela excedente na competência indicada pela instituição.
- Fechar uma fatura grava o valor oficial. Pagar faz a baixa da F1 pela tela do cartão, pelo dashboard ou pela obrigação vinculada. A data efetiva pode anteceder o vencimento.
- O pagamento parcial usa o **total acumulado pago**, uma única data e uma única carteira na obrigação F1. A atualização substitui os dados da baixa anterior e acerta a diferença financeira. Pagamentos parciais independentes em carteiras ou datas distintas exigem conferência nessa versão. O estorno reverte o acumulado integral.
- O painel de cartões exibe 12 competências. A comparação usa até cinco anos e parcela em até 60 vezes. O comprometimento da renda usa o total das faturas da competência dividido pela soma das receitas recebidas e a receber. A área de parcelas que terminam identifica o valor da última parcela conhecida.
- O cadastro guarda somente os quatro dígitos finais opcionais. Use observações para contexto financeiro sem incluir número completo, código de segurança, senha ou dados de acesso.

## Migration e compatibilidade

A migration da F4 pressupõe a presença dos scripts de recorrências e assinaturas e a aplicação das migrations F1, F2 e F3 de `sql/updates`. [Script da F4](../sql/updates/20261218_fin_cartoes_credito.sql)

O script cria `FIN_Cartoes`, `FIN_CartoesFaturas`, `FIN_CartoesCompras`, `FIN_CartoesParcelas` e `FIN_CartoesAjustes` em uma transação com `XACT_ABORT` e rollback explícito em caso de falha. As chaves únicas protegem a recorrência, o ciclo, o número da parcela e o vínculo da obrigação. O schema é aditivo e a aplicação F3 pode continuar em execução entre a aplicação da migration e a publicação da F4. Antes da migration, o Financeiro preserva o cálculo F1–F3 e a página de cartões informa a dependência.

## Homologação

1. Execute `python -m tests.sqlserver_financeiro`. A suíte cria e remove um banco descartável no LocalDB, provoca uma falha na migration F4 para verificar o rollback e reaplica os scripts F1 a F4. Repita com `--adaptador-pymssql` para exercitar o adaptador de produção com transporte simulado sobre o mesmo SQL Server local.
2. Crie uma recorrência sintética de R$ 4.000,00 e materialize as competências atual e anterior. Baixe a antiga com valor e data diferentes do previsto. No cadastro do cartão, confira a prévia, confirme o vínculo e verifique o histórico anterior.
3. Cadastre R$ 2.300,00 como incluídos e R$ 587,84 como adicionais. Abra **Ver composição** na fatura e confira o saldo previsto mensal e o planejamento. Informe R$ 4.350,00 como total oficial, registre uma baixa parcial e quite o saldo pela outra tela. Repita a baixa e confira que a carteira mudou apenas R$ 4.350,00. Estorne e confira a recomposição do saldo e da obrigação.
4. Compare cartões perto do fechamento. Na F3, simule a mesma proposta em dois cartões e alterne a opção de estimativa. Confira vencimentos, impacto e a ausência de movimentações reais nos cenários.
5. Valide o limite informado, a projeção estimada, os créditos, um parcelamento iniciado e o calendário em fevereiro. Com dois usuários, confira a visibilidade familiar e o bloqueio de alteração por outro titular.
6. Execute `python -m unittest discover -s tests` com configuração de teste e `node --test` para os arquivos `tests/*.test.cjs`. Confira a interface em computador e celular.

### Cenário validado

Em uma compra fictícia em 02/01/2027, a referência à vista foi de R$ 8.800,00. A entrada de R$ 2.500,00 e as 12 parcelas de R$ 587,84 totalizaram R$ 9.554,08. A composição do simulador registrou uma entrada e 12 parcelas por proposta. Com uma reserva mínima de R$ 5.000,00, as três opções exigiram atenção.

| Cartão | Fechamento / vencimento | Primeira fatura simulada | Menor saldo | Margem sobre a reserva |
| --- | --- | --- | --- | --- |
| A | 2 / 10 | 10/01/2027 | R$ 4.106,68 | −R$ 893,32 |
| B | 1 / 10 | 10/02/2027, com ciclo seguinte selecionado | R$ 4.306,68 | −R$ 693,32 |
| C | 20 / 27 | 27/01/2027 | R$ 4.106,68 | −R$ 893,32 |

O vínculo da recorrência manteve o saldo previsto em R$ 18.200,00 no cenário local. Informar R$ 4.350,00 como total oficial manteve o saldo da carteira em R$ 16.000,00. A quitação pela tela de cartões e pelo dashboard refletiu nas duas telas. O relatório da categoria somou a baixa de R$ 4.350,00 e duas outras faturas de R$ 1.000,00, totalizando R$ 6.350,00. A edição da estimativa de janeiro preservou novembro e fevereiro.

A homologação usou Edge em 1440 × 900 e 390 × 844. O Railway confirmou `DB_BACKEND=pymssql` em produção. O LocalDB validou `pyodbc` nativo e o código do adaptador `pymssql` com transporte simulado. O teste nativo de conexão `pymssql` requer uma instância SQL Server TCP de homologação. A suíte da F3 original passou com a migration F4 aplicada.

## Rollback da aplicação

Antes do uso da F4, volte à versão anterior da aplicação preservando as tabelas novas. Depois de registrar compras ou faturas oficiais na F4, congele alterações e confira cada obrigação vinculada com a composição auditável. A versão F3 lerá os campos legados da despesa e os pagamentos já registrados na F1. Estimativas compostas, valores oficiais e datas específicas da F4 ficam nas tabelas novas. Coordene a conciliação dessas divergências com o responsável financeiro antes de reativar a versão anterior. Mantenha backup e preserve as tabelas para eventual retorno à F4.
