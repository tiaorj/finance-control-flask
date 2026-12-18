"""Adapta as propostas da F3 aos vencimentos das faturas, somente em memória."""
from dataclasses import replace
from datetime import date

from services.financeiro.calculos import ZERO
from services.financeiro.cartoes import competencia, opcoes_ciclo
from services.financeiro.cartoes_dados import fatura_do_mes
from services.financeiro.recorrencias import somar_meses


class CartoesSimulacao:
    def __init__(self, contextos, hoje):
        self.contextos = contextos
        self.hoje = hoje

    def _contexto(self, id):
        c = self.contextos.get(id)
        if not c or not c['cartao'].Ativo:
            raise ValueError('Selecione um cartão ativo da sua conta.')
        return c

    def vencimentos(self, id, dia, quantidade, tardia=False):
        c = self._contexto(id)
        opcoes = opcoes_ciclo(c['cartao'], dia, {mes: fatura_do_mes(c, mes, self.hoje) for mes in c['faturas']})
        mes = opcoes[-1 if tardia else 0][0]
        return [fatura_do_mes(c, somar_meses(mes, i), self.hoje)['vencimento'] for i in range(quantidade)]

    def preparar(self, dados):
        """Completa apenas os vencimentos automáticos, preservando o documento original."""
        propostas = []
        for p in dados['propostas']:
            proposta = dict(p)
            id = p.get('cartao_id')
            if id:
                if not id.isdecimal() or len(id) > 10:
                    raise ValueError('Cartão inválido.')
                self._contexto(int(id))
                if p.get('pagamento') != 'credito':
                    raise ValueError('Selecione pagamento por crédito para usar um cartão.')
                manual = p.get('vencimento_manual') == '1' or p.get('personalizado') is True
                dia = date.fromisoformat(dados['data'])
                if p['modo'] == 'vista':
                    if manual and not p.get('primeira'):
                        raise ValueError('Informe o vencimento manual desta compra no crédito.')
                    proposta['data_credito'] = p.get('primeira') if manual else self.vencimentos(
                        int(id), dia, 1, p.get('ciclo_tardio') == '1',
                    )[0].isoformat()
                elif not manual:
                    n = p.get('quantidade', '')
                    if not n.isdecimal() or len(n) > 2 or not 1 <= int(n) <= 60:
                        raise ValueError('Informe de 1 a 60 parcelas.')
                    dias = self.vencimentos(int(id), dia, int(n), p.get('ciclo_tardio') == '1')
                    proposta['primeira'] = dias[0].isoformat()
                    proposta['datas_cartao'] = [d.isoformat() for d in dias]
            propostas.append(proposta)
        return dict(dados, propostas=propostas)

    def reposicionar(self, proposta, destino):
        if not proposta.cartao_id or proposta.vencimento_manual:
            return proposta
        datas = self.vencimentos(proposta.cartao_id, destino, len(proposta.parcelas) or 1, proposta.ciclo_tardio)
        if not proposta.parcelas:
            return replace(proposta, data_credito=datas[0])
        return replace(proposta, parcelas=tuple(replace(p, data=d) for p, d in zip(proposta.parcelas, datas)))

    def impacto(self, proposta, eventos):
        if not proposta.cartao_id or not proposta.incluida_estimativa:
            return eventos
        c = self._contexto(proposta.cartao_id)
        consumo = {}
        ajustados = []
        for e in eventos:
            if e.descricao.startswith('Entrada'):
                ajustados.append(e)
                continue
            mes = competencia(e.dia)
            if mes not in consumo:
                f = fatura_do_mes(c, mes, self.hoje)
                # Só existe folga se o orçamento já contém uma obrigação a pagar.
                estimativa_livre = f['estimativa'] - f['incluido']
                if f['oficial'] is not None:
                    estimativa_livre = f['oficial'] - f['conhecido']
                consumo[mes] = min(f['restante'], max(estimativa_livre, ZERO))
                if f['ambiguo'] or f['ignorada']:
                    consumo[mes] = ZERO
            absorvido = min(-e.valor, consumo[mes])
            consumo[mes] -= absorvido
            ajustados.append(replace(e, valor=e.valor + absorvido,
                                     descricao=f'{e.descricao} · incluído na fatura: R$ {absorvido:.2f}'))
        return ajustados
