from datetime import date
from decimal import Decimal
from types import SimpleNamespace
import unittest

from services.financeiro.cartoes import calendario, calcular_limite, compor_fatura, dividir_parcelas, opcoes_ciclo


class CartoesTest(unittest.TestCase):
    def test_estimativa_detalhamento_e_oficial(self):
        parte = dict(valor=Decimal('2300'), incluida=True)
        extra = dict(valor=Decimal('587.84'), incluida=False)
        for componentes, total, nao_detalhado in (
            ([], '4000', '4000'),
            ([parte], '4000', '1700'),
            ([dict(parte, valor=Decimal('4000'))], '4000', '0'),
            ([dict(parte, valor=Decimal('4500'))], '4500', '0'),
            ([parte, extra], '4587.84', '1700'),
        ):
            with self.subTest(total=total, componentes=componentes):
                fatura = compor_fatura(4000, 4000, componentes)
                self.assertEqual(fatura['total'], Decimal(total))
                self.assertEqual(fatura['nao_detalhado'], Decimal(nao_detalhado))

        abaixo = compor_fatura(4000, 4000, [parte], oficial=3850)
        self.assertEqual(abaixo['diferenca'], Decimal('-150'))
        self.assertEqual(abaixo['percentual'], Decimal('-3.75'))
        self.assertEqual(abaixo['nao_detalhado'], Decimal('1550'))
        acima = compor_fatura(4000, 4000, [parte, extra], oficial=4350)
        self.assertEqual(acima['total'], Decimal('4350'))
        self.assertEqual(acima['diferenca'], Decimal('350'))
        divergente = compor_fatura(4000, 4000, [dict(parte, valor=4500)], oficial=4350)
        self.assertEqual(divergente['divergencia'], Decimal('150'))

    def test_parcial_antecipado_estorno_e_legado(self):
        dia, vence = date(2026, 12, 17), date(2027, 1, 5)
        parcial = compor_fatura(4000, 4000, oficial=4350, real=1500, data_pagamento=dia, hoje=dia, vencimento=vence)
        self.assertEqual(parcial['restante'], Decimal('2850'))
        self.assertEqual(parcial['status'], 'Parcialmente paga')
        quitada = compor_fatura(4000, 4000, real=3800, quitada=True)
        self.assertEqual(quitada['pago'], Decimal('3800'))
        self.assertEqual(quitada['restante'], Decimal('0'))
        estorno = compor_fatura(4000, 4000, oficial=4350, hoje=dia, vencimento=vence, fechada=True)
        self.assertEqual(estorno['restante'], Decimal('4350'))
        self.assertEqual(estorno['status'], 'Fechada')

    def test_virada_de_ano_e_fevereiro(self):
        self.assertEqual(calendario(date(2027, 1, 1), 30, 8),
                         (date(2026, 12, 1), date(2026, 12, 30), date(2027, 1, 8)))
        self.assertEqual(calendario(date(2028, 2, 1), 30, 31)[1:],
                         (date(2028, 2, 28), date(2028, 2, 29)))
        self.assertEqual(calendario(date(2027, 2, 1), 31, 31)[1:],
                         (date(2027, 1, 31), date(2027, 2, 28)))

    def test_ciclos_no_fechamento_e_datas_confirmadas(self):
        cartao = SimpleNamespace(DiaFechamento=20, DiaVencimento=27)
        mes = date(2026, 12, 1)
        jan = date(2027, 1, 1)
        for dia in (18, 20, 22):
            self.assertEqual([m for m, *_ in opcoes_ciclo(cartao, mes.replace(day=dia), {})], [mes, jan])
        self.assertEqual([m for m, *_ in opcoes_ciclo(cartao, mes.replace(day=23), {})], [jan])
        datas = {mes: dict(fechamento=mes.replace(day=23), vencimento=mes.replace(day=29))}
        self.assertEqual(opcoes_ciclo(cartao, mes.replace(day=22), datas)[0],
                         (mes, mes.replace(day=23), mes.replace(day=29)))

    def test_centavos_e_limite_apenas_de_compras_conhecidas(self):
        self.assertEqual(dividir_parcelas('100.01', 3), tuple(map(Decimal, ('33.34', '33.34', '33.33'))))
        self.assertEqual(dividir_parcelas('100.01', 3, '33.33'), tuple(map(Decimal, ('33.33', '33.33', '33.35'))))
        with self.assertRaises(ValueError):
            dividir_parcelas(100, 3, 50)

        dia = date(2026, 12, 17)
        faturas = [
            compor_fatura(4000, 4000, [dict(valor=2300, incluida=True)], real=1000, data_pagamento=dia),
            compor_fatura(4000, 4000, [dict(valor=200, incluida=False)]),
            compor_fatura(4000, 4000),
        ]
        limite = calcular_limite(12000, faturas, 9500, dia)
        self.assertEqual(limite['comprometido'], Decimal('1500'))
        self.assertEqual(limite['estimado'], Decimal('10500'))
        self.assertEqual(limite['informado'], Decimal('9500'))
        self.assertEqual(limite['diferenca'], Decimal('-1000'))
