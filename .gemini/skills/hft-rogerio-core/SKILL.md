---
name: hft-rogerio-core
description: Regras de Ouro e Arquitetura Mestra do Robô de Investimentos Rogério M5 HFT. Use sempre que for modificar o robô ou validar sua lógica operacional.
---

# 🤖 HFT Rogério M5 Core (v2.1.1)

Esta skill define as diretrizes fundamentais de engenharia e negócios para o robô de alta frequência.

## 🏆 Regras de Ouro (Invioláveis)
1. **SESSÃO LIMPA:** Resultados nunca são persistidos. Todo início é P&L $0.00.
2. **RESET INSTABILIDADE:** Se detectar instabilidade enquanto espera o par, reseta para IDLE imediatamente.
3. **LOCKDOWN RIGOROSO:** Só libera um ativo se seu P&L individual for estritamente **positivo (> 0)**.
4. **RECONEXÃO INFINITA:** Monitoramento de socket deve ser ininterrupto.
5. **ZERO LATENCY FOCUS:** Nunca adicione logs bloqueantes, I/O pesado ou dashboards complexas que aumentem o jitter.

## 🏗️ Arquitetura Operacional (M5 Institutional)
*   **T-2 (Veto):** Verifica se o bloco anterior já era instável. Se sim, ignora para evitar ruído.
*   **T-1 (Instabilidade):** Procura padrão institucional de reversão.
*   **T (Par):** Confirma se houve velas da mesma cor (V4=V5 ou V5=V6).
*   **Sniper:** Entrada no segundo 59.999 do Par (Gatilho baseado em EMA de latência).
*   **Martingale V9:** Recuperação agressiva baseada na cor da V8, sem esperar servidor.

## 🛠️ Tech Stack
*   **Python 3.10+**: Asyncio nativo.
*   **IQ Option API**: Customizada para chamadas em thread separada (`to_thread`).
*   **Precision**: Gatilhos em milissegundos com drift de servidor compensado.
