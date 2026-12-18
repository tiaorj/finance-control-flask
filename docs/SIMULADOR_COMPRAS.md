# Posso comprar?

Em **Financeiro → Posso comprar?**, informe o preço de referência no Pix, a data da compra e uma proposta por condição de pagamento. O atalho **Simular compra** do Planejamento mantém a visão individual ou familiar. A reserva da F2 preenche a tela inicial. Alterações feitas aqui valem para a simulação.

## Propostas e composição

- Adicione até 12 propostas de até 60 parcelas cada. Para parcelas iguais, a primeira data serve de âncora. Os meses curtos usam o último dia disponível e os meses seguintes retomam o dia da âncora.
- Informe se o total da loja cobre somente as parcelas ou a compra inteira. O resultado usa os valores do cronograma e mostra a diferença para a loja. **Editar cronograma** permite alterar datas e valores individuais. O ajuste explícito à cotação muda a última parcela e exige que ela permaneça positiva.
- A proposta favorita define as análises de data, entrada estimada e imprevisto. Os destaques de custo, prestação e margem são separados. A menor prestação usa a maior parcela de cada proposta, evitando que uma única parcela pequena distorça o ranking. O equilíbrio prioriza o risco conhecido, depois o menor custo e a maior margem. Propostas sem dados suficientes ficam fora desse destaque.
- Use **Ver composição** nos cenários para rastrear a entrada, parcelas, pagamentos à vista, eventos atuais, recorrências e imprevistos. O gráfico marca os dias abaixo da reserva e os negativos. Cada proposta usa o mesmo horizonte e a mesma posição inicial.

## Regras financeiras

O serviço usa o motor da F2, a posição real de caixa do usuário e o conjunto de eventos autorizado pela visão escolhida. As compras e os imprevistos entram como eventos em memória. Receitas antigas não confirmadas ficam fora. As despesas vencidas continuam no fluxo. A visão família inclui compromissos compartilhados e usa o saldo, a reserva padrão e os documentos salvos do titular.

A projeção termina no fim do mês do último compromisso analisado, limitada a cinco anos desde hoje. A data final pode cortar o último mês quando coincide com o limite. Nenhum vencimento aceito fica fora do cálculo. Comprometimento mensal é a relação entre despesas e receitas projetadas. Um mês conta como comprometido quando suas despesas superam a renda, inclusive quando há despesas e nenhuma entrada prevista.

O saldo após a entrada considera o fluxo original daquele dia e a entrada separadamente. O saldo no último pagamento inclui todos os eventos do dia. Eventos da F2 têm precisão diária. A taxa implícita mensal usa valor presente e períodos de 30 dias, quando os pagamentos permitem uma solução não negativa em relação ao Pix. O acréscimo percentual total é calculado separadamente.

- **Verde** preserva a reserva e atende à margem adicional durante todo o período.
- **Amarelo** indica que o saldo toca a reserva ou fica aquém dela ou da margem adicional, sem ficar negativo.
- **Vermelho** indica saldo diário negativo quando há posição de caixa conhecida, inclusive se outros dados da cobertura estiverem incompletos.
- **Cinza** indica dados insuficientes, saldo real sem fonte cadastrada ou divergência na cotação ainda sem confirmação. Meses sem receita ou despesa podem ser confirmados pelo usuário após revisar a previsão. O recálculo das condições salvas volta a exigir essa confirmação se a cobertura estiver incompleta.

## Entrada, datas e imprevistos

- A entrada real compara as condições parceladas cadastradas e usa a maior entrada entre as que preservam a reserva. A estimativa usa o preço de referência e as datas da proposta favorita. Com fator, multiplica o principal financiado pelo fator informado. Com taxa, calcula prestações pelo valor presente dos seus vencimentos. A entrada estimada é a maior em centavos que mantém o saldo em pelo menos a reserva em todos os dias. A margem adicional continua visível como critério de classificação. Confirme a estimativa com o fornecedor.
- A comparação de datas testa hoje, 15, 30, 60 e 90 dias e a data personalizada, quando informada. Mantém o intervalo manual até o primeiro vencimento. Em um cronograma personalizado, desloca cada vencimento pelo mesmo número de dias. Datas incompatíveis com os limites são identificadas na comparação.
- O imprevisto altera apenas a simulação. Despesas extras e aumentos mensais adicionam eventos. A redução de renda abate até o valor da receita projetada em cada mês. O atraso desloca uma única receita identificada por data e, se necessário, pela descrição. Receitas ausentes ou ambíguas precisam ser verificadas. A análise compara a classificação antes e depois do imprevisto.

## Persistência e migration

Depois das migrations da F1 e F2, aplique `sql/updates/20261217_fin_simulador_compras.sql` no banco de homologação. A migration é transacional e idempotente. Cria `FIN_SimulacoesCompra`, seu índice por titular e uma restrição para o documento JSON. O documento guarda as condições originais de todas as propostas e os ajustes manuais escolhidos. Nenhum lançamento, receita, saldo, carteira ou reserva global é alterado.

A restrição usa `ISJSON` e exige SQL Server 2016 ou posterior. A migration adiciona somente a tabela e o índice da F3, portanto pode ser aplicada com a versão da F2 ainda em execução.

Cada consulta e alteração de documento é limitada ao proprietário. O campo de revisão evita substituir silenciosamente edições concorrentes. **Recalcular condições salvas** preserva os parâmetros e atualiza a data da análise. Se um vencimento já passou, edite as datas manualmente. Arquivamento é reversível. Exclusão exige confirmação. A duplicação cria uma nova simulação com as mesmas condições e sem data de análise.

Para rollback, volte à versão anterior do aplicativo e preserve a tabela de simulações para recuperar as propostas salvas.

## Homologação

1. Configure uma cópia local do esquema com dados fictícios. Aplique as migrations anteriores e depois a migration da F3. Configure o fuso `America/Sao_Paulo` e desative o scheduler no ambiente de teste.
2. Abra o Planejamento, acione **Simular compra** e compare uma proposta Pix com pelo menos duas parceladas. Confira o menor saldo de todo o período e os eventos em **Ver composição**.
3. Altere a última parcela em um centavo, confira a diferença e acione a reconciliação. Teste entrada estimada, datas alternativas e um imprevisto. Verifique a preservação dos saldos reais.
4. Salve, recalcule, duplique, arquive, restaure e exclua uma simulação. Teste com dois usuários, incluindo a visão familiar. Confirme que cada um acessa apenas suas simulações.
5. Execute `python -m unittest discover -s tests` e `node --test` com os arquivos `tests/*.test.cjs`. Em Windows com SQL Server LocalDB e ODBC Driver 17, `python -m tests.sqlserver_financeiro` aplica e reaplica a migration em um banco descartável.

A F4 tratará cartões, fechamento e vencimento de faturas e o vínculo entre parcelas e faturas. As datas da F3 são informadas na proposta. O cadastro de propostas continua separado da efetivação financeira.
