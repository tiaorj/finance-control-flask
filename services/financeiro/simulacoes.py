from services.financeiro.calculos import ZERO, dinheiro
from services.financeiro.projecoes import Evento
from services.financeiro.recorrencias import somar_meses

TIPOS = {
    'receita': 'Receita adicional',
    'despesa': 'Despesa adicional',
    'salario': 'Alteração de salário',
    'reducao': 'Redução de despesas',
    'extraordinario': 'Gasto extraordinário',
}


def eventos_simulados(tipo, valor, dia, inicio, fim, mensal=False):
    """Salário é a diferença em relação ao valor já previsto."""
    if tipo not in TIPOS or not inicio <= dia <= fim or not valor or (valor < ZERO and tipo != 'salario'):
        raise ValueError('Confira o tipo, o valor e a data do ajuste simulado.')
    categoria = 'receita' if tipo in ('receita', 'salario') else 'despesa'
    valor = dinheiro(valor) if tipo in ('receita', 'salario', 'reducao') else -dinheiro(valor)
    eventos = [Evento(dia, valor, categoria, 'Simulação', dia.replace(day=1), TIPOS[tipo], dia)]
    if mensal:
        for deslocamento in range(1, 61):
            data = somar_meses(dia, deslocamento)
            if data > fim:
                break
            eventos.append(Evento(data, valor, categoria, 'Simulação', data.replace(day=1), TIPOS[tipo], data))
    return eventos
