# Roadmap financeiro

| Fase | Escopo | Status |
| --- | --- | --- |
| F1 | Datas efetivas, baixas, estornos, carteiras e consistência do caixa | Implementada, com validação local |
| F2 | Projeção acumulada, reserva mínima, planejamento e cenários temporários | Implementada, com validação local |
| F3 | Simulador inteligente de compras | Implementada, com validação local |
| F4 | Gestão de cartões de crédito e faturas | Homologada localmente, pendente de publicação |
| F5 | Cofres, reservas, moedas e viagens | Futuro |
| F6 | Assistente financeiro com IA | Futuro |
| F7 | Leitura inteligente de documentos | Futuro |
| F8 | Alertas e análises financeiras automáticas | Futuro |

As fases F1 a F4 usam cálculos determinísticos. A lógica de projeção, recorrências, cartões e cenários fica em `services/financeiro` e retorna dados estruturados.

[Validação, migrations e rollback](PLANEJAMENTO_FINANCEIRO.md)

[Simulador de compras, homologação e migration](SIMULADOR_COMPRAS.md)

[Cartões de crédito, migration, homologação e rollback](CARTOES_CREDITO.md)
