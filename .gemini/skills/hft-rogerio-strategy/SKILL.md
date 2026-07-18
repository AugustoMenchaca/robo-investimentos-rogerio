---
name: hft-rogerio-strategy
description: Especialista na Estratégia M5 Institutional. Use para modificar regras de entrada, análise de velas ou lógica de Martingale.
---

# 🎯 HFT Rogério M5 — Estratégia Sniper Skill

Especialista na análise de blocos de 15 minutos e execução de ordens Sniper.

## 🕵️ Auditoria e Lógica (strategies/)
1. **Cálculo de Blocos:** O robô trabalha com blocos de 15m fixos (00, 15, 30, 45).
2. **V4-V6 Validation:** O "Par" só é confirmado se as velas V4/V5 ou V5/V6 tiverem a mesma cor. Caso contrário, busca por instabilidade continua.
3. **Sincronização Retroativa:** Ao iniciar, o robô deve olhar até 45 minutos atrás para reconstruir o estado atual sem esperar o próximo ciclo de 15m.
4. **MG V9 (Next Candle):** Em caso de loss na V8, a entrada na V9 é feita IMEDIATAMENTE baseada na cor da V8, ignorando confirmações tardias de servidor.

## 🛑 Gestão de Sinais
*   **Cooldown:** Evitar múltiplas entradas no mesmo bloco de sinal (800s de cooldown).
*   **Veto de Dobra:** Se a instabilidade (T-1) for idêntica à do bloco anterior (T-2), o sinal é descartado como ruído/tendência forte.
