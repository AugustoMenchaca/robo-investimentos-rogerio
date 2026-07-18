---
name: hft-rogerio-api
description: Especialista em IQClient e comunicação de baixa latência. Use para trabalhar com o core de conexão, drift de servidor e execução de ordens.
---

# 📡 HFT Rogério M5 — API Client Skill

Especialista em manter a conexão ultra-estável e sincronizada com os servidores da IQ Option.

## ⚙️ Regras Técnicas (core/)
1. **EMA Latency:** A latência é recalculada via EMA (alpha=0.3 ou 0.5) para reagir instantaneamente a picos de rede.
2. **Drift Compensation:** O `server_time_drift` deve ser atualizado periodicamente para compensar dessincronia local.
3. **Threading Safety:** Chamadas para `api.buy` ou `api.get_candles` DEVEM usar `asyncio.to_thread` para não bloquear o loop de eventos.
4. **Ideal Trigger:** O gatilho Sniper (`ideal_trigger_ms`) é dinâmico e depende da latência e drift atuais.
5. **Streams Resilientes:** Ao reconectar, todos os streams de velas (`start_candles_stream`) devem ser reiniciados.

## 🚨 Monitoramento
*   **Reconexão Automática:** Intervalo de 15s para checagem de pulso do socket.
*   **Backoff:** Se a conexão cair, o robô deve tentar indefinidamente sem crashar.
