---
name: hft-rogerio-models
description: Especialista em Gestão de Estados e Lockdown. Use para modificar AssetState, transições de fases ou lógica de P&L.
---

# 🧬 HFT Rogério M5 — Modelos e Estados Skill

Especialista em garantir a integridade dos dados e o fluxo de transição entre estados operacionais.

## 🔄 Fluxo de Estado (models/)
1. **IDLE:** Aguardando início de um bloco de 15m.
2. **INSTABILITY:** Detectou reversão. Aguardando o bloco de confirmação (Par).
3. **PAIR:** Par confirmado. Aguardando o milissegundo exato da Sniper (V7).
4. **SNIPER:** Execução da ordem em andamento.

## 🔒 Regras de Lockdown
*   **Trigger:** Entra em lockdown individual se um sinal resultar em LOSS total após Martingale V9.
*   **Recovery:** Ativa o `valor_recuperacao` calculado para cobrir o prejuízo no próximo sinal disponível.
*   **Release:** Só libera (`liberar_lockdown`) se o `pnl_acumulado` do ativo for > 0.
*   **Lockdown Global:** Se um ativo está em lockdown, outros ativos saudáveis podem ser bloqueados de operar para preservar margem (opcional/conforme config).
