from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from zoneinfo import ZoneInfo

CENTAVO = Decimal('0.01')
ZERO = Decimal('0.00')


def dinheiro(valor):
    try:
        numero = Decimal(str(valor)) if valor is not None else ZERO
        if not numero.is_finite():
            raise ValueError('Informe um valor monetário válido.')
        return numero.quantize(CENTAVO, rounding=ROUND_HALF_UP)
    except InvalidOperation as exc:
        raise ValueError('Informe um valor monetário válido.') from exc


def ler_valor(valor):
    if valor is None or not str(valor).strip():
        raise ValueError('Informe um valor monetário.')
    limpo = str(valor).replace('R$', '').replace(' ', '').replace('\xa0', '')
    if ',' in limpo:
        limpo = limpo.replace('.', '').replace(',', '.')
    return dinheiro(limpo)


def hoje_financeiro():
    return datetime.now(ZoneInfo('America/Sao_Paulo')).date()


def data_efetiva(valor):
    dia = date.fromisoformat(valor) if valor else hoje_financeiro()
    if dia > hoje_financeiro():
        raise ValueError('A data efetiva não pode ser futura.')
    return dia


def restante_renda(previsto, real, efetiva):
    real = dinheiro(real)
    if real > ZERO and not efetiva:
        return ZERO  # Registros legados marcados como recebidos.
    return max(dinheiro(previsto) - real, ZERO)
