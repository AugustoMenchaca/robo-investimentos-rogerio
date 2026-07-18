# 🤖 Rogério M5 — Framework de Automação Assíncrona e Simulação de Operações

Framework experimental de automação, simulação de operações e processamento paralelo assíncrono baseado no ecossistema Python. O projeto é focado em engenharia de sistemas de baixa latência e alta performance, implementando um modelo distribuído e isolado de controle de tarefas por meio de subprocessos.

---

## 🏗️ 1. Arquitetura de Software (Manager-Worker)

O sistema foi arquitetado para mitigar gargalos do Global Interpreter Lock (GIL) do Python e evitar conflitos de cache ou memory leaks comuns em ambientes multithread monolíticos.

```
                  +-------------------+
                  |   Manager (Main)  |
                  +-------------------+
                            |
         +------------------+------------------+
         |                                     |
+------------------+                  +------------------+
| Worker (Ativo A) |                  | Worker (Ativo B) |
| (Processo Filho) |                  | (Processo Filho) |
+------------------+                  +------------------+
```

*   **Manager (`main.py`):** Atua como o orquestrador principal da sessão. É responsável por carregar as configurações do sistema, realizar a validação inicial das credenciais e coordenar a inicialização/finalização de cada thread de trabalho.
*   **Workers (`worker.py`):** Cada ativo ou tarefa selecionada executa de forma totalmente isolada em seu próprio processo nativo do Windows. Isso garante:
    *   **Isolamento total de memória:** Sem compartilhamento de cache ou vazamento de estado entre tarefas concorrentes.
    *   **Performance de Elite:** A latência de processamento de cada worker é reduzida para a faixa de **0.1ms ~ 0.5ms**, aproveitando múltiplos cores físicos do processador.
    *   **Workers Invisíveis:** Os subprocessos rodam em segundo plano de forma silenciosa, sem poluir a área de trabalho do usuário.

---

## 🧠 2. Máquina de Estados (Pipeline M5)

A lógica central de monitoramento opera como uma máquina de estados linear baseada no pipeline M5:

1.  **IDLE (T-3 Veto):** Analisa a estabilidade estrutural do contexto local. Se detectar oscilações incomuns, veta a transição e mantém o estado em IDLE.
2.  **INSTABILITY (T-2):** Busca detecção de padrões de volatilidade e desequilíbrios estruturais. Apenas avança se o estado anterior (T-3) tiver sido validado.
3.  **PAIR (T-1):** Fase de pareamento e validação de padrões simétricos de fechamento.
4.  **SNIPER (T):** Momento da execução assíncrona da operação com base nas coordenadas temporais validadas nas fases anteriores.

---

## 🌐 3. Resiliência de Rede & Rotação de Proxies

Para garantir estabilidade em conexões simultâneas de múltiplos workers e mitigar bloqueios de IP (*rate limiting*), o framework suporta **rotação de proxy HTTP por worker**:

*   Cada processo filho recebe um endereço de proxy exclusivo (via técnica *round-robin*).
*   Se o proxy associado falhar, o worker tenta reconexão usando proxies secundários ou retorna para a conexão direta padrão, garantindo tolerância a falhas.

---

## 🛠️ 4. Instalação e Execução

### Pré-requisitos
*   Python 3.10 ou superior
*   Sistema Operacional Windows (recomendado devido às otimizações de processo)

### Instalação rápida

1.  **Clone o repositório:**
    ```bash
    git clone https://github.com/AugustoMenchaca/robo-investimentos-rogerio.git
    cd robo-investimentos-rogerio
    ```

2.  **Crie e ative um ambiente virtual:**
    ```bash
    python -m venv .venv
    .venv\Scripts\activate
    ```

3.  **Instale as dependências:**
    ```bash
    pip install -r requirements.txt
    ```

4.  **Configure as credenciais:**
    *   Copie o arquivo de exemplo:
        ```bash
        copy settings.example.json settings.json
        ```
    *   Edite o `settings.json` adicionando seu e-mail e sua senha (codificada em Base64).

5.  **Execute o Manager:**
    ```bash
    python main.py
    ```

---

## ⚖️ 5. Isenção de Responsabilidade (Disclaimer)

**ESTE SOFTWARE É EXCLUSIVAMENTE PARA FINS ACADÊMICOS, DIDÁTICOS E DE SIMULAÇÃO.** 

O código fornecido é uma prova de conceito focada na otimização de processamento paralelo com Asyncio e isolamento de processos no Windows. O desenvolvedor não se responsabiliza por perdas financeiras decorrentes da utilização deste código em ambientes de conta real. Operar no mercado financeiro envolve riscos significativos de perda de capital. Use por sua conta e risco, preferencialmente em modo de demonstração/treinamento (*PRACTICE*).
