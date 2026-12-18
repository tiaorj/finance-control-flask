"""Cenários temporários de compra sobre o motor de projeção da F2."""
from collections import Counter
from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR, localcontext
import re

from services.financeiro.calculos import CENTAVO, ZERO, dinheiro, ler_valor
from services.financeiro.projecoes import Evento, fim_projecao, projetar
from services.financeiro.recorrencias import somar_meses

MAX_PROPOSTAS = 12
MAX_PARCELAS = 60
MAX_VALOR = Decimal('9999999999999.99')
PAGAMENTOS = {'pix': 'Pix', 'debito': 'Débito', 'boleto': 'Boleto',
              'dinheiro': 'Dinheiro', 'credito': 'Crédito', 'outro': 'Outro'}
IMPREVISTOS = {'extra': 'Despesa inesperada', 'renda': 'Redução temporária da renda',
               'atraso': 'Atraso no recebimento de salário', 'aumento': 'Aumento mensal de despesas'}
CLASSIFICACOES = {
    'verde': ('Dentro do orçamento', 'success'),
    'amarelo': ('Exige atenção', 'warning'),
    'vermelho': ('Orçamento comprometido', 'danger'),
    'cinza': ('Dados insuficientes', 'secondary'),
}


@dataclass(frozen=True)
class Parcela:
    data: date
    valor: Decimal


@dataclass(frozen=True)
class Proposta:
    fornecedor: str
    pagamento: str
    modo: str
    vista: Decimal
    entrada: Decimal
    data_entrada: date | None
    parcelas: tuple[Parcela, ...]
    total_loja: Decimal | None
    tipo_total: str
    valor_padrao: Decimal
    cronograma_personalizado: bool
    cartao_id: int | None = None
    incluida_estimativa: bool = False
    vencimento_manual: bool = False
    ciclo_tardio: bool = False
    data_credito: date | None = None

    @property
    def total_parcelas(self):
        return sum((p.valor for p in self.parcelas), ZERO)

    @property
    def total(self):
        return self.entrada + self.total_parcelas if self.parcelas else self.vista

    @property
    def total_informado(self):
        if self.total_loja is None:
            return None
        return self.total_loja + self.entrada if self.tipo_total == 'parcelas' else self.total_loja


@dataclass(frozen=True)
class Compra:
    nome: str
    categoria: str
    data: date
    referencia_pix: Decimal
    reserva: Decimal
    margem: Decimal
    observacoes: str
    visao: str
    cobertura_confirmada: bool
    favorita: int
    propostas: tuple[Proposta, ...]
    comparar_datas: bool
    data_alternativa: date | None
    estimativa: dict
    imprevisto: dict


def _texto(dados, chave, limite, obrigatorio=False):
    valor = dados.get(chave, '')
    if not isinstance(valor, str) or len(valor.strip()) > limite or (obrigatorio and not valor.strip()):
        raise ValueError(f'Confira o campo {chave.replace("_", " ")} (até {limite} caracteres).')
    return valor.strip()


def _valor(valor, rotulo, opcional=False):
    if valor in (None, ''):
        if opcional:
            return None
        raise ValueError(f'Informe {rotulo}.')
    texto = str(valor).strip()
    if not re.fullmatch(r'(?:[0-9]+(?:\.[0-9]{1,2})?|(?:[0-9]+|[0-9]{1,3}(?:\.[0-9]{3})+),[0-9]{1,2})', texto):
        raise ValueError(f'Informe {rotulo} com valor não negativo e até duas casas decimais.')
    numero = ler_valor(texto)
    if numero > MAX_VALOR:
        raise ValueError(f'O valor de {rotulo} excede o limite.')
    return numero


def _inteiro(valor, minimo, maximo, nome):
    if not re.fullmatch(r'[0-9]{1,10}', str(valor)) or not minimo <= int(valor) <= maximo:
        raise ValueError(f'Informe {nome} entre {minimo} e {maximo}.')
    return int(valor)


def _data(valor, hoje, limite, rotulo):
    try:
        dia = date.fromisoformat(valor)
    except (TypeError, ValueError) as erro:
        raise ValueError(f'Informe uma data válida para {rotulo}.') from erro
    if not hoje <= dia <= limite:
        raise ValueError(f'A data de {rotulo} deve ficar entre hoje e {limite:%d/%m/%Y}.')
    return dia


def _proposta(dados, compra, hoje, limite):
    fornecedor = _texto(dados, 'fornecedor', 140, obrigatorio=True)
    modo, pagamento = dados.get('modo'), dados.get('pagamento')
    if modo not in ('vista', 'parcelado') or not isinstance(pagamento, str) or pagamento not in PAGAMENTOS:
        raise ValueError('Escolha a forma e o modo de pagamento.')
    vista = _valor(dados.get('vista'), 'o valor à vista da proposta')
    if not vista:
        raise ValueError('O valor à vista da proposta deve ser maior que zero.')
    total_loja = _valor(dados.get('total_loja'), 'o total informado pela loja', opcional=True)
    tipo_total = dados.get('tipo_total', 'compra')
    if tipo_total not in ('compra', 'parcelas') or (modo == 'vista' and tipo_total != 'compra'):
        raise ValueError('Confira se o total da loja inclui a entrada.')
    entrada, data_entrada, parcelas, valor_padrao = ZERO, None, (), ZERO
    personalizado = modo == 'parcelado' and dados.get('personalizado') is True
    if modo == 'parcelado':
        entrada = _valor(dados.get('entrada'), 'o valor da entrada', opcional=True) or ZERO
        if entrada:
            data_entrada = _data(dados.get('data_entrada'), hoje, limite, 'pagamento da entrada')
        minimo = max(compra, data_entrada or compra)
        n = _inteiro(dados.get('quantidade'), 1, MAX_PARCELAS, 'a quantidade de parcelas')
        valor_padrao = _valor(dados.get('valor_parcela'), 'o valor da parcela', opcional=personalizado) or ZERO
        if personalizado:
            itens = dados.get('parcelas')
            if not isinstance(itens, list) or len(itens) != n or not all(isinstance(item, dict) for item in itens):
                raise ValueError('O cronograma deve conter a quantidade de parcelas informada.')
            parcelas = tuple(Parcela(_data(p.get('data'), minimo, limite, 'vencimento da parcela'),
                                    _valor(p.get('valor'), 'o valor da parcela')) for p in itens)
            if any(p.data > q.data for p, q in zip(parcelas, parcelas[1:])):
                raise ValueError('Ordene as parcelas por vencimento.')
        elif dados.get('datas_cartao'):
            datas = dados['datas_cartao']
            if len(datas) != n:
                raise ValueError('O cronograma do cartão deve ter todos os vencimentos.')
            parcelas = tuple(Parcela(_data(d, minimo, limite, 'parcela do cartão'), valor_padrao) for d in datas)
        else:
            primeira = _data(dados.get('primeira'), minimo, limite, 'primeira parcela')
            if somar_meses(primeira, n - 1) > limite:
                raise ValueError('O último vencimento ultrapassa o limite de cinco anos da projeção.')
            parcelas = tuple(Parcela(somar_meses(primeira, i), valor_padrao) for i in range(n))
        if any(not p.valor for p in parcelas):
            raise ValueError('Cada parcela deve ser maior que zero.')
    cartao = _inteiro(dados.get('cartao_id'), 1, 2147483647, 'o cartão') if dados.get('cartao_id') else None
    credito = _data(dados['data_credito'], compra, limite, 'vencimento do cartão') if dados.get('data_credito') else None
    return Proposta(fornecedor, pagamento, modo, vista, entrada, data_entrada, parcelas,
                    total_loja, tipo_total, valor_padrao, personalizado, cartao,
                    bool(cartao and dados.get('incluida_estimativa') == '1'),
                    personalizado or dados.get('vencimento_manual') == '1',
                    dados.get('ciclo_tardio') == '1', credito)


def ler_compra(dados, hoje, reserva_padrao):
    limite = fim_projecao(hoje, 'custom', somar_meses(hoje, 60))
    data = _data(dados.get('data'), hoje, limite, 'compra')
    itens = dados.get('propostas')
    if not isinstance(itens, list) or not 1 <= len(itens) <= MAX_PROPOSTAS:
        raise ValueError(f'Informe de uma a {MAX_PROPOSTAS} propostas.')
    propostas = []
    for indice, item in enumerate(itens, 1):
        try:
            if not isinstance(item, dict):
                raise ValueError('Proposta inválida.')
            propostas.append(_proposta(item, data, hoje, limite))
        except ValueError as erro:
            raise ValueError(f'Proposta {indice}. {erro}') from erro
    reserva = _valor(dados.get('reserva'), 'a reserva', opcional=True)
    comparar = dados.get('comparar_datas') == '1'
    alternativa = dados.get('data_alternativa')
    alternativa = _data(alternativa, hoje, limite, 'compra alternativa') if comparar and alternativa else None
    estimativa = {}
    if dados.get('estimar') == '1':
        tipo = dados.get('tipo_estimativa')
        fator = dados.get('taxa_fator')
        if tipo not in ('taxa', 'fator') or not re.fullmatch(r'[0-9]{1,3}(?:[.,][0-9]{1,6})?', str(fator)):
            raise ValueError('Informe a taxa mensal (%) ou o fator para estimar a entrada.')
        numero = Decimal(str(fator).replace(',', '.'))
        if (tipo == 'fator' and not 1 <= numero <= 10) or (tipo == 'taxa' and not ZERO <= numero <= 30):
            raise ValueError('Use um fator de 1 a 10 ou uma taxa mensal de 0% a 30%.')
        estimativa = {'tipo': tipo, 'numero': numero}
    imprevisto = {}
    tipo = dados.get('tipo_imprevisto')
    if tipo:
        if not isinstance(tipo, str) or tipo not in IMPREVISTOS:
            raise ValueError('Escolha um imprevisto válido.')
        imprevisto = {'tipo': tipo, 'data': _data(dados.get('data_imprevisto'), hoje, limite, 'imprevisto')}
        if tipo == 'atraso':
            imprevisto['dias'] = _inteiro(dados.get('dias_atraso'), 1, 180, 'os dias de atraso')
            imprevisto['descricao'] = _texto(dados, 'receita_atrasada', 150)
            if imprevisto['data'] + timedelta(days=imprevisto['dias']) > limite:
                raise ValueError('O recebimento adiado fica fora do horizonte da projeção.')
        else:
            imprevisto['valor'] = _valor(dados.get('valor_imprevisto'), 'o valor do imprevisto')
            if not imprevisto['valor']:
                raise ValueError('O valor do imprevisto deve ser maior que zero.')
            imprevisto['meses'] = (_inteiro(dados.get('meses_imprevisto'), 1, 24, 'a duração do imprevisto')
                                   if tipo in ('renda', 'aumento') else 1)
            if somar_meses(imprevisto['data'], imprevisto['meses'] - 1) > limite:
                raise ValueError('O imprevisto ultrapassa o horizonte da projeção.')
    pix = _valor(dados.get('referencia_pix'), 'o preço de referência no Pix')
    if not pix:
        raise ValueError('O preço de referência no Pix deve ser maior que zero.')
    return Compra(
        _texto(dados, 'nome', 140, obrigatorio=True), _texto(dados, 'categoria', 100),
        data, pix, reserva_padrao if reserva is None else reserva,
        _valor(dados.get('margem'), 'a margem adicional', opcional=True) or ZERO,
        _texto(dados, 'observacoes', 2000), 'familia' if dados.get('visao') == 'familia' else 'individual',
        dados.get('cobertura_confirmada') == '1',
        _inteiro(dados.get('favorita', '0'), 0, len(propostas) - 1, 'o número da proposta favorita'),
        tuple(propostas), comparar, alternativa, estimativa, imprevisto,
    )


def eventos_compra(compra, proposta):
    if not proposta.parcelas:
        pagamentos = [(proposta.data_credito or compra.data, proposta.vista, 'À vista')]
    else:
        pagamentos = [(p.data, p.valor, f'Parcela {i}/{len(proposta.parcelas)}')
                      for i, p in enumerate(proposta.parcelas, 1)]
        if proposta.entrada:
            pagamentos.insert(0, (proposta.data_entrada, proposta.entrada, 'Entrada'))
    return [Evento(dia, -valor, 'despesa', 'Simulação de compra', dia.replace(day=1),
                   f'{tipo} · {compra.nome} · {proposta.fornecedor}', dia,
                   regra_id=proposta.cartao_id, fonte_regra='FIN_Cartoes' if proposta.cartao_id else None)
            for dia, valor, tipo in pagamentos if valor]


def _fim_mes(dia):
    return somar_meses(dia.replace(day=1), 1) - timedelta(days=1)


def deslocar_proposta(compra, proposta, destino):
    delta = destino - compra.data
    entrada = proposta.data_entrada + delta if proposta.data_entrada else None
    if proposta.cronograma_personalizado:
        parcelas = tuple(replace(p, data=p.data + delta) for p in proposta.parcelas)
    elif proposta.parcelas:
        primeira = proposta.parcelas[0].data + delta
        parcelas = tuple(replace(p, data=somar_meses(primeira, i)) for i, p in enumerate(proposta.parcelas))
    else:
        parcelas = ()
    credito = proposta.data_credito + delta if proposta.data_credito else None
    return replace(proposta, data_entrada=entrada, parcelas=parcelas, data_credito=credito)


def horizonte(compra, hoje, cartoes=None):
    limite = somar_meses(hoje, 60)
    ultima = max([compra.data] + [e.dia for p in compra.propostas for e in eventos_compra(compra, p)])
    variantes = []
    if compra.comparar_datas:
        datas = {hoje + timedelta(days=d) for d in (0, 15, 30, 60, 90)}
        if compra.data_alternativa:
            datas.add(compra.data_alternativa)
        for dia in sorted(datas):
            proposta = deslocar_proposta(compra, compra.propostas[compra.favorita], dia)
            if cartoes:
                proposta = cartoes.reposicionar(proposta, dia)
            dias = [e.dia for e in eventos_compra(replace(compra, data=dia), proposta)]
            motivo = None
            if min(dias) < hoje or max(dias) > limite:
                motivo = 'O cronograma deslocado tem vencimentos fora do período suportado.'
            elif proposta.parcelas and proposta.data_entrada and proposta.data_entrada > proposta.parcelas[0].data:
                motivo = 'O vencimento da primeira parcela ficou antes da data da entrada.'
            else:
                ultima = max(ultima, max(dias))
            variantes.append((dia, proposta, motivo))
    if compra.imprevisto:
        i = compra.imprevisto
        ate = (i['data'] + timedelta(days=i['dias']) if i['tipo'] == 'atraso'
               else somar_meses(i['data'], i['meses'] - 1))
        ultima = max(ultima, ate)
    return min(_fim_mes(ultima), limite), variantes


def juros_implicitos(compra, proposta):
    """Resolve a taxa mensal pela equivalência ao Pix; mês financeiro de 30 dias."""
    if not proposta.parcelas:
        return None
    eventos = eventos_compra(compra, proposta)
    if any(e.dia < compra.data for e in eventos) or proposta.total < compra.referencia_pix:
        return None
    futuros = [e for e in eventos if e.dia > compra.data]
    financiado = compra.referencia_pix + sum((e.valor for e in eventos if e.dia == compra.data), ZERO)
    if not futuros or financiado <= ZERO:
        return None
    if proposta.total == compra.referencia_pix:
        return ZERO
    with localcontext() as ctx:
        ctx.prec = 34

        def valor_presente(taxa):
            return sum((-e.valor / ((1 + taxa) ** (Decimal((e.dia - compra.data).days) / 30))
                        for e in futuros), ZERO)

        baixo, alto = ZERO, Decimal('10')
        if valor_presente(alto) > financiado:
            return None
        for _ in range(64):
            meio = (alto + baixo) / 2
            if valor_presente(meio) > financiado:
                baixo = meio
            else:
                alto = meio
        return dinheiro((alto + baixo) * 50)


def cobertura(base, efetivos, fontes, confirmada):
    totais = {(m['mes'], tipo): m[campo] for m in base['meses']
              for tipo, campo in [('receita', 'receitas'), ('despesa', 'despesas')]}
    for evento in efetivos:
        chave = (evento.dia.replace(day=1), evento.tipo)
        totais[chave] = totais.get(chave, ZERO) + abs(evento.valor)
    lacunas = [(mes, tipo) for (mes, tipo), valor in totais.items() if valor <= ZERO]
    faltas = [] if fontes else ['Cadastre uma carteira ativa ou informe o saldo bancário.']
    if lacunas and not confirmada:
        faltas.append('Há meses sem receitas ou despesas registradas. Confira a cobertura do período.')
    return {'faltas': faltas, 'lacunas': sorted(lacunas), 'confirmada': confirmada,
            'saldo_conhecido': bool(fontes)}


def classificar(dados, reserva, margem, faltas=(), saldo_conhecido=True):
    minimo = dados['minimo']
    motivos = list(faltas)
    if minimo < ZERO and saldo_conhecido:
        estado = 'vermelho'
        motivos.append('Há saldo diário negativo no período.')
    elif faltas:
        estado = 'cinza'
    elif minimo <= reserva or minimo < reserva + margem:
        estado = 'amarelo'
        motivos.append('O menor saldo atinge ou fica abaixo da reserva ou da margem adicional.')
    else:
        estado = 'verde'
        motivos.append('A reserva e a margem adicional são preservadas durante todo o período.')
    rotulo, cor = CLASSIFICACOES[estado]
    return dict(estado=estado, rotulo=rotulo, cor=cor, motivos=motivos)


def _diferenca_loja(proposta):
    return proposta.total - proposta.total_informado if proposta.total_informado is not None else None


def _classificar_proposta(compra, proposta, simulado, qualidade):
    faltas = list(qualidade['faltas'])
    if _diferenca_loja(proposta):
        faltas.append('Confirme o cronograma e o total informado pela loja.')
    return classificar(simulado, compra.reserva, compra.margem, faltas, qualidade['saldo_conhecido'])


def _resultado(compra, proposta, base, eventos, simulado, qualidade):
    dias = {d['data']: d['saldo'] for d in simulado['dias']}
    ultimo = max(e.dia for e in eventos)
    fim = simulado['dias'][-1]['data']
    acrescimo = proposta.total - compra.referencia_pix
    por_mes = []
    meses_incompletos = {mes for mes, _ in qualidade['lacunas']} if not qualidade['confirmada'] else set()
    for original, teste in zip(base['meses'], simulado['meses']):
        mes = teste['mes']
        componentes = [evento for evento in eventos if evento.competencia == mes]
        parcelas = -sum((e.valor for e in componentes if e.descricao.startswith('Parcela ')), ZERO)
        faltas_mes = ['Confira a cobertura deste mês.'] if mes in meses_incompletos else []
        if not qualidade['saldo_conhecido']:
            faltas_mes.append('Informe o saldo disponível.')
        estado_mes = classificar(teste, compra.reserva, compra.margem, faltas_mes, qualidade['saldo_conhecido'])
        por_mes.append(dict(
            mes=mes, saldo_base=original['final'], entrada=-sum((e.valor for e in componentes
                                                                  if e.descricao.startswith('Entrada')), ZERO),
            vista=-sum((e.valor for e in componentes if e.descricao.startswith('À vista')), ZERO),
            parcelas=parcelas, saldo=teste['final'], diferenca=teste['final']-original['final'],
            margem=teste['margem'], situacao=estado_mes['rotulo'], cor=estado_mes['cor'],
            comprometimento=dinheiro(teste['despesas'] * 100 / teste['receitas'])
            if teste['receitas'] > ZERO else None,
            comprometido=teste['despesas'] > teste['receitas'],
        ))
    risco_base = classificar(base, compra.reserva, compra.margem, qualidade['faltas'], qualidade['saldo_conhecido'])
    risco = _classificar_proposta(compra, proposta, simulado, qualidade)
    saldo_entrada = None
    if proposta.data_entrada:
        na_data = next(d['saldo'] for d in base['dias'] if d['data'] == proposta.data_entrada)
        anteriores = sum((e.valor for e in eventos if e.dia < proposta.data_entrada), ZERO)
        saldo_entrada = na_data + anteriores - proposta.entrada
    return dict(
        proposta=proposta, projecao=simulado, meses=por_mes, classificacao=risco,
        classificacao_base=risco_base, perda_no_minimo=base['minimo'] - simulado['minimo'],
        cruzamentos_novos={
            'negativo': simulado['primeiro_negativo'] is not None
            and (base['primeiro_negativo'] is None or simulado['primeiro_negativo'] < base['primeiro_negativo']),
            'reserva': simulado['primeiro_abaixo'] is not None
            and (base['primeiro_abaixo'] is None or simulado['primeiro_abaixo'] < base['primeiro_abaixo']),
        },
        saldo_entrada=saldo_entrada,
        saldo_mes_compra=dias[min(_fim_mes(compra.data), fim)], saldo_final=dias[ultimo],
        ultimo=ultimo, acrescimo=acrescimo, percentual=dinheiro(acrescimo * 100 / compra.referencia_pix),
        taxa=juros_implicitos(compra, proposta),
        diferenca_loja=_diferenca_loja(proposta),
        meses_comprometidos=sum(m['comprometido'] for m in por_mes),
    )


def destaques(resultados):
    indices = range(len(resultados))
    por_custo = lambda i: (resultados[i]['proposta'].total, i)
    parceladas = [i for i in indices if resultados[i]['proposta'].parcelas]
    classes = {'verde': 0, 'amarelo': 1, 'vermelho': 2, 'cinza': 3}
    avaliaveis = [i for i in indices if resultados[i]['classificacao']['estado'] != 'cinza']
    return dict(
        custo=min(indices, key=por_custo),
        parcela=min(parceladas, key=lambda i: (max(p.valor for p in resultados[i]['proposta'].parcelas),
                                               *por_custo(i))) if parceladas else None,
        reserva=min(indices, key=lambda i: (-resultados[i]['projecao']['margem'], *por_custo(i))),
        equilibrio=min(avaliaveis, key=lambda i: (
            classes[resultados[i]['classificacao']['estado']], resultados[i]['proposta'].total,
            -resultados[i]['projecao']['margem'], i,
        )) if avaliaveis else None,
    )


def aplicar_imprevisto(eventos, dados):
    tipo, dia = dados['tipo'], dados['data']
    if tipo == 'atraso':
        descricao = dados.get('descricao', '').casefold()
        fontes = [e for e in eventos if e.tipo == 'receita' and e.valor > ZERO
                  and e.dia == dia and (not descricao or descricao == e.descricao.strip().casefold())]
        if len(fontes) != 1:
            raise ValueError('Para adiar o salário, indique uma data e descrição que identifiquem uma única receita da projeção.')
        alvo = fontes[0]
        nova_data = dia + timedelta(days=dados['dias'])
        novo = replace(alvo, dia=nova_data, data_original=dia,
                       descricao=f'Recebimento adiado · {alvo.descricao}', origem='Simulação de imprevisto')
        return [novo if e is alvo else e for e in eventos], []

    valor, meses = dados['valor'], dados['meses']
    if tipo in ('extra', 'aumento'):
        adicionais = [
            Evento(data, -valor, 'despesa', 'Simulação de imprevisto', data.replace(day=1), IMPREVISTOS[tipo], data)
            for data in (somar_meses(dia, i) for i in range(meses))
        ]
        return list(eventos) + adicionais, []

    a_reduzir = {somar_meses(dia.replace(day=1), i): valor for i in range(meses)}
    ajustes = []
    for e in sorted(eventos, key=lambda evento: evento.dia):
        chave = e.dia.replace(day=1)
        if e.tipo == 'receita' and e.dia >= dia and e.valor > ZERO and a_reduzir.get(chave, ZERO) > ZERO:
            reducao = min(a_reduzir[chave], e.valor)
            a_reduzir[chave] -= reducao
            ajustes.append(replace(e, valor=-reducao, origem='Simulação de imprevisto',
                                    descricao=f'Redução temporária · {e.descricao}'))
    avisos = [f'{mes:%m/%Y}: a receita prevista não cobre toda a redução informada.'
              for mes, restante in a_reduzir.items() if restante]
    return list(eventos) + ajustes, avisos


def _parcelas_estimadas(proposta, compra, entrada, coeficiente):
    financiado = compra.referencia_pix - entrada
    acumulado = ZERO
    parcelas = []
    for i, p in enumerate(proposta.parcelas, 1):
        total = dinheiro(financiado * coeficiente * i)
        parcelas.append(Parcela(p.data, total - acumulado))
        acumulado = total
    return tuple(parcelas)


def entrada_maxima(compra, proposta, base, eventos_base, fim, hoje, qualidade):
    if not proposta.parcelas:
        return {'motivo': 'Escolha uma proposta parcelada para estimar novas prestações.'}
    if qualidade['faltas']:
        return {'motivo': 'Confirme a cobertura financeira antes de estimar uma entrada.'}
    data = proposta.data_entrada or compra.data
    if base['inicial'] < compra.reserva:
        return {'motivo': 'O saldo inicial já está abaixo da reserva.'}
    with localcontext() as ctx:
        ctx.prec = 40
        n = len(proposta.parcelas)
        numero = compra.estimativa['numero']
        if compra.estimativa['tipo'] == 'taxa':
            taxa = numero / 100
            coeficiente = 1 / sum(((1 + taxa) ** (-Decimal((p.data - compra.data).days) / 30)
                                   for p in proposta.parcelas), ZERO)
        else:
            coeficiente = numero / n
        inferior, superior = 0, int(compra.referencia_pix / CENTAVO)
        parcelas_por_dia = Counter(p.data for p in proposta.parcelas)
        quitadas = 0
        # A restrição de cada dia é afim na entrada, antes do arredondamento cumulativo.
        # Resolver os dois limites permite cenários em que elevar a entrada reduz o custo no fim.
        for d in base['dias']:
            quitadas += parcelas_por_dia[d['data']]
            coef = coeficiente * quitadas
            inclinacao = (1 if d['data'] >= data else 0) - coef
            folga = (d['saldo'] - compra.reserva + CENTAVO / 2 - compra.referencia_pix * coef) / CENTAVO
            if inclinacao > 0:
                superior = min(superior, int((folga / inclinacao).to_integral_value(rounding=ROUND_CEILING)) - 1)
            elif inclinacao < 0:
                inferior = max(inferior, int((folga / inclinacao).to_integral_value(rounding=ROUND_FLOOR)) + 1)
            elif folga <= 0:
                return {'motivo': 'As condições estimadas já violam a reserva em parte do período.'}
        if superior < inferior:
            return {'motivo': 'Nenhuma entrada preserva a reserva nestas condições estimadas.'}
        entrada = superior * CENTAVO
        parcelas = _parcelas_estimadas(proposta, compra, entrada, coeficiente)
    estimada = replace(proposta, vista=compra.referencia_pix, entrada=entrada, data_entrada=data,
                       parcelas=parcelas, total_loja=None)
    eventos = eventos_compra(compra, estimada)
    projecao = projetar(base['inicial'], eventos_base + eventos, hoje, fim, compra.reserva)
    if projecao['minimo'] < compra.reserva:
        return {'motivo': 'O cálculo em centavos não confirmou a preservação da reserva.'}
    projecao['composicao']['fontes'] = base['composicao'].get('fontes', [])
    return dict(entrada=entrada, menor_parcela=min(p.valor for p in parcelas),
                maior_parcela=max(p.valor for p in parcelas), saldo=projecao['final'],
                margem=projecao['margem'], parcelas=parcelas, composicao=projecao['composicao'],
                motivo='Estima a maior entrada em centavos que preserva a reserva em todos os dias, recalculando as prestações.')


def analisar(compra, panorama, hoje, fim, variantes=(), efetivos=(), cartoes=None):
    """Calcula todas as propostas sobre o mesmo conjunto de dados, sem gravar lançamentos."""
    base = panorama
    eventos_base = [linha['evento'] for linha in base['composicao']['eventos']]
    fontes = base['composicao'].get('fontes', [])
    qualidade = cobertura(base, efetivos, fontes, compra.cobertura_confirmada)
    def eventos_simulacao(compra, proposta):
        eventos = eventos_compra(compra, proposta)
        return cartoes.impacto(proposta, eventos) if cartoes else eventos

    resultados = []
    for proposta in compra.propostas:
        eventos = eventos_simulacao(compra, proposta)
        simulado = projetar(base['inicial'], eventos_base + eventos, hoje, fim, compra.reserva)
        simulado['composicao']['fontes'] = fontes
        resultados.append(_resultado(compra, proposta, base, eventos, simulado, qualidade))

    datas = []
    for data, proposta, motivo in variantes:
        if motivo:
            datas.append(dict(data=data, motivo=motivo))
            continue
        eventos = eventos_simulacao(replace(compra, data=data), proposta)
        simulado = projetar(base['inicial'], eventos_base + eventos, hoje, fim, compra.reserva)
        simulado['composicao']['fontes'] = fontes
        classificacao = _classificar_proposta(compra, proposta, simulado, qualidade)
        datas.append(dict(data=data, minimo=simulado['minimo'], margem=simulado['margem'],
                          saldo=simulado['final'], classificacao=classificacao,
                          preserva=simulado['minimo'] >= compra.reserva and classificacao['estado'] != 'cinza',
                          primeiro_vencimento=proposta.parcelas[0].data if proposta.parcelas else None,
                          composicao=simulado['composicao']))
    reais = [r for r in resultados if r['proposta'].parcelas and not qualidade['faltas']
             and not r['diferenca_loja'] and r['projecao']['minimo'] >= compra.reserva]
    resposta = dict(
        original=base, resultados=resultados, qualidade=qualidade, destaques=destaques(resultados),
        datas=datas, primeira_data=next((d['data'] for d in datas if d.get('preserva')), None),
        entrada_real=max(reais, key=lambda r: (r['proposta'].entrada, -r['proposta'].total), default=None),
    )
    favorita = compra.propostas[compra.favorita]
    if compra.estimativa:
        resposta['estimada'] = entrada_maxima(compra, favorita, base, eventos_base, fim, hoje, qualidade)
    if compra.imprevisto:
        try:
            alterados, avisos = aplicar_imprevisto(eventos_base, compra.imprevisto)
            projecao = projetar(base['inicial'], alterados + eventos_simulacao(compra, favorita), hoje, fim, compra.reserva)
            projecao['composicao']['fontes'] = fontes
            resposta['imprevisto'] = dict(
                projecao=projecao, classificacao=_classificar_proposta(compra, favorita, projecao, qualidade),
                avisos=avisos, anterior=resultados[compra.favorita]['classificacao'],
            )
        except ValueError as erro:
            resposta['imprevisto'] = {'erro': str(erro)}
    return resposta
