# Rogério M5 HFT — Revisão de Código: Erros de Inserção de ID de Ativo/Moeda na API IQ Option

**Data da revisão:** 02/07/2026  
**Escopo:** inserção, resolução e validação de identificadores de ativos (currency/asset IDs) na integração com a IQ Option API.  
**Artefatos analisados:** `main.py`, `core/api_client.py`, `core/worker.py`, `strategies/m5_institutional.py`, `settings.json`, `requirements.txt` e a biblioteca `iqoptionapi` (versão 7.1.1, não fixada).

---

## 1. Resumo Executivo

A arquitetura atual do robô depende de que o nome textual do ativo (por exemplo, `EURUSD-OTC`) seja convertido em um ID numérico da corretora e inserido no dicionário `OP_code.ACTIVES` da biblioteca `iqoptionapi` **antes** de qualquer chamada de compra ou assinatura de candles. Nossa revisão identificou uma falha crítica na fronteira entre o wrapper `IQClient` e a `stable_api`: enquanto a função `stable_api.buy` espera receber o **nome string** do ativo e realiza internamente a consulta `OP_code.ACTIVES[ACTIVES]`, existem caminhos de execução em que um ID numérico ou um nome não resolvido pode chegar até a corretora, resultando em `KeyError`, ordem recusada ou, pior, ordens enviadas para o ativo errado.

O problema é agravado por silenciamentos intencionais. O `_apply_stable_api_patch` intercepta `get_candles` e retorna `None` quando o ativo não está nas constantes, mascarando falhas de resolução. O método `buy` de `IQClient` não replica a verificação que existe em `start_candles_stream`, confiando cegamente no nome que vem da estratégia. Além disso, a estratégia `M5Strategy` não normaliza o nome do ativo, então espaços em branco, caixa diferente ou caracteres mal formatados passam diretamente para a API. Em conjunto, esses pontos criam uma superfície de risco que pode causar perdas silenciosas ou falhas de execução em ambiente de alta frequência.

A boa notícia é que o robô já possui uma infraestrutura de injeção (`inject_asset_into_constants`) e uma validação robusta de ativos (`get_valid_otc_assets`). A recomendação central deste relatório é **tornar essa validação obrigatória e unificar a resolução de IDs** para todos os caminhos: configuração salva, seleção automática e seleção manual. Com ajustes cirúrgicos — validar antes de comprar, propagar erros em vez de silenciá-los e normalizar nomes na estratégia — o sistema pode eliminar a classe de defeitos relacionada a IDs de ativos.

---

## 2. Metodologia

A revisão foi conduzida com base nos seguintes passos:

1. **Leitura estática do código-fonte do projeto** (`main.py`, `core/api_client.py`, `core/worker.py`, `strategies/m5_institutional.py`, `settings.json`, `requirements.txt`).
2. **Mapeamento do fluxo de dados do ativo:** desde `settings.json` e a seleção do usuário em `main.py`, passando pelo `IQClient`, até a execução das ordens em `M5Strategy`.
3. **Análise da biblioteca `iqoptionapi`:** inspeção das assinaturas de `stable_api.buy`, `get_candles`, `start_candles_stream` e do mecanismo `OP_code.ACTIVES`, conforme documentado no código-fonte da versão 7.1.1.
4. **Identificação de falhas de contorno:** foco nos pontos em que um nome de ativo textual é transformado em ID numérico e repassado para a corretora.
5. **Avaliação de impacto:** classificação dos achados em severidade CRÍTICO, ALTO, MÉDIO ou BAIXO, com base na probabilidade de causar ordens falhas, perdas financeiras ou comportamento silencioso.

Nenhum código do projeto foi modificado durante esta revisão.

---

## 3. Achados

| # | Categoria | Severidade | Arquivo | Linha(s) | Descrição | Causa Raiz | Recomendação |
|---|-----------|------------|---------|----------|-----------|------------|--------------|
| 1 | Integração com biblioteca | **CRÍTICO** | `iqoptionapi/stable_api.py` | `buy`: ~902; `get_all_ACTIVES_OPCODE` / `update_ACTIVES_OPCODE`: ~169, ~172, ~232 | `stable_api.buy` espera o **nome string** do ativo, consulta `OP_code.ACTIVES[ACTIVES]` e repassa o ID numérico para `buyv3`. Se um ID numérico for passado diretamente, ocorre `KeyError` ou falha silenciosa na corretora. | A `stable_api` usa o nome textual como chave de um dicionário interno (`OP_code.ACTIVES`) e não aceita inteiros como chave primária. | Garantir que `IQClient.buy` receba e passe apenas nomes string já resolvidos em `OP_code.ACTIVES`. Remover atalhos que convertem ID numérico em chave. |
| 2 | Wrapper de ordens | **CRÍTICO / ALTO** | `core/api_client.py` | `buy`: 513–555 | O método `IQClient.buy` encaminha `ativo` diretamente para `self.api.buy` sem verificar se o nome está em `OP_code.ACTIVES`, sem chamar `inject_asset_into_constants` e sem fallback local. | O wrapper replica a assinatura da corretora, mas não a validação de pré-condição que existe em `start_candles_stream`. | Antes de chamar `self.api.buy`, invocar `self.inject_asset_into_constants(ativo)` e abortar com erro claro se `ativo not in OP_code.ACTIVES`. |
| 3 | Patch silencioso | **ALTO** | `core/api_client.py` | `_apply_stable_api_patch`: 78–96 | O patch de `get_candles` retorna `None` quando o ativo não é encontrado em `OP_code.ACTIVES`, suprimindo a mensagem nativa `"not found on consts"`. | A intenção foi reduzir poluição de logs, mas o efeito colateral é ocultar ativos não resolvidos dos chamadores. | Substituir o retorno `None` silencioso por uma exceção específica (ex.: `AssetNotResolvedError`) ou, no mínimo, log de warning com ação corretiva. |
| 4 | Validação na estratégia | **ALTO** | `strategies/m5_institutional.py` | `buy`: 316, 376; `worker.py`: 56, 65 | `M5Strategy` usa `estado.nome` diretamente nas chamadas `self.client.buy`. Não há normalização (uppercase/strip) nem validação do nome do ativo. | A estratégia confia no nome propagado pelo processo filho; um erro de digitação, espaço ou caixa incorreta chega intacto à corretora. | Adicionar sanitização obrigatória do nome (`ativo.strip().upper()`) e validar contra `OP_code.ACTIVES` antes de enviar ordens. |
| 5 | Cobertura de validação | **MÉDIO** | `main.py` | `get_valid_otc_assets` chamado apenas em 105; caminho não-validado em 127–168 | A validação completa (`get_valid_otc_assets`) só é executada quando o usuário reutiliza configurações salvas. No caminho de descoberta automática e seleção manual, `ativos_escolhidos` é aceito sem nova validação. | O fluxo de configuração salva segue um ramo exclusivo; o ramo de descoberta parte do pressuposto de que `ativos_disponiveis` já foi validado, mas ativos selecionados manualmente podem perder essa garantia. | Chamar `get_valid_otc_assets(min_payout=cfg.payout_minimo, ativos_alvo=ativos_escolhidos)` **sempre** após a seleção final, independentemente da origem (salva, automática ou manual). |
| 6 | Lógica de resolução complexa | **MÉDIO** | `core/api_client.py` | `inject_asset_into_constants`: 324–425 | O mapeador universal usa múltiplas heurísticas de fallback (opcode, `get_all_init`, `initialization_data`, matching sintético). Para ativos OTC novos ou renomeados, o matching pode falhar ou escolher ID incorreto. | A corretora não expõe um endpoint estável de mapeamento nome→ID; o código tenta adivinhar por aproximação textual. | Manter cache persistente de mapeamentos validados, registrar cada resolução bem-sucedida e emitir alerta quando fallback sintético for utilizado. |
| 7 | Fragilidade por monkey patch | **BAIXO** | `core/api_client.py` | `_apply_anti_crash_patch`: 50–76; `_apply_stable_api_patch`: 78–96 | Os patches alteram funções internas da biblioteca (`ws_client.candle_generated_realtime`, `IQ_Option.get_candles`). Atualizações da `iqoptionapi` podem quebrar esses patches sem aviso. | Dependência de estruturas internas não documentadas da biblioteca de terceiros. | Fixar a versão da `iqoptionapi` em `requirements.txt`; adicionar testes de regressão que detectem mudanças nas assinaturas patcheadas; considerar envolver a manutenção via wrapper em vez de monkey patch. |

---

### Agrupamento por Categoria

#### Conversão de ID
- Findings: **#1**

O único finding desta categoria revela o ponto mais crítico da fronteira com a biblioteca `iqoptionapi`: a `stable_api.buy` espera um nome textual e faz a conversão interna para ID numérico. Qualquer passagem direta de número ou nome não resolvido quebra a chave `OP_code.ACTIVES`, podendo gerar `KeyError` ou ordens direcionadas ao ativo errado. Esse ponto define o comportamento correto esperado por todos os demais wrappers.

#### Validação de Moeda
- Findings: **#2, #4, #5**

Os findings desta categoria cobrem todo o caminho do nome do ativo até a ordem: o wrapper `IQClient.buy` não valida a chave (#2), a estratégia `M5Strategy` usa o nome cru sem normalização (#4) e o fluxo de configuração salva é o único que realiza validação completa (#5). Juntos, eles mostram que a validação existe em partes do sistema, mas não é obrigatória nem uniforme, permitindo que nomes mal formatados ou ativos inválidos cheguem à corretora.

#### Cache de Payouts
- Findings: **Nenhum finding nesta categoria.**

#### Injeção em Constants
- Findings: **#6**

Este finding isola a complexidade do mapeador universal `inject_asset_into_constants`. Como a corretora não oferece um endpoint estável de nome→ID, o código recorre a múltiplas heurísticas de fallback que podem falhar ou escolher identificadores incorretos para ativos OTC novos ou renomeados. A manutenção de um cache validado e o registro de cada resolução são essenciais para tornar essa injeção previsível.

#### Tratamento de Erro
- Findings: **#3, #7**

Os findings desta categoria tratam da fragilidade introduzida por silenciamentos e dependências de estruturas internas da biblioteca. O patch de `get_candles` retorna `None` em vez de propagar o erro (#3), enquanto os monkey patches dependem de assinaturas não documentadas que podem quebrar em upgrades (#7). Em conjunto, eles indicam que falhas na fronteira com a IQ Option API tendem a ser mascaradas em vez de corrigidas, dificultando a detecção precoce de regressões.

---

### Recomendações Prioritárias de Correção

As recomendações a seguir focam exclusivamente nos achados de severidade **CRÍTICO** e **ALTO** (#1 a #4). Elas devem ser tratadas antes dos demais itens do relatório e antes de qualquer deploy em produção.

---

#### #1 — `stable_api.buy` espera nome string do ativo, não ID numérico
- **Prioridade:** P0 (CRÍTICO)
- **Implementação recomendada:**
  1. Em `core/api_client.py`, certifique-se de que `IQClient.buy` sempre receba o ativo como string (`str(ativo)`).
  2. Antes de repassar para `self.api.buy`, valide que o valor não seja numérico puro (ex.: `isinstance(ativo, int) or ativo.isdigit()`).
  3. Garanta que a resolução para `OP_code.ACTIVES` seja feita pelo próprio `inject_asset_into_constants`, e que `self.api.buy` receba o nome textual já presente nas constantes.
  4. Documente no docstring de `IQClient.buy` que o parâmetro deve ser o nome string do ativo (ex.: `"EURUSD-OTC"`).
- **Resultado esperado:** A biblioteca `stable_api.buy` consegue consultar `OP_code.ACTIVES[nome]` sem `KeyError`, e o ID numérico correto é repassado internamente para `buyv3`.
- **Risco se não corrigido:** `KeyError` na biblioteca ou envio de ordem com chave inválida, podendo causar falha silenciosa, ordem recusada ou execução no ativo/errado, com perda financeira direta.

---

#### #2 — `IQClient.buy` encaminha ativo sem validação/injeção
- **Prioridade:** P0/P1 (CRÍTICO / ALTO)
- **Implementação recomendada:**
  1. No método `IQClient.buy` (`core/api_client.py`, linhas 513–555), no início do método, execute:
     ```python
     ativo = str(ativo).strip().upper()
     if not self.inject_asset_into_constants(ativo):
         raise AssetNotResolvedError(f"Ativo '{ativo}' não pôde ser resolvido em OP_code.ACTIVES")
     if ativo not in OP_code.ACTIVES:
         raise AssetNotResolvedError(f"Ativo '{ativo}' ausente em OP_code.ACTIVES após injeção")
     ```
  2. Crie a exceção `AssetNotResolvedError` em um módulo de exceções compartilhado (ou em `core/api_client.py`) para que a estratégia possa capturar e tratar de forma adequada.
  3. Remova qualquer fallback que tente chamar `self.api.buy` sem a validação acima.
- **Resultado esperado:** Nenhuma ordem chega à corretora sem que o ativo esteja confirmado como chave válida em `OP_code.ACTIVES`.
- **Risco se não corrigido:** Ativos inexistentes, renomeados ou mal formatados são enviados para a API, resultando em ordens rejeitadas silenciosamente ou direcionadas a outro ativo, com potencial de perda financeira.

---

#### #3 — `_apply_stable_api_patch` retorna `None` silenciosamente ao falhar resolução
- **Prioridade:** P1 (ALTO)
- **Implementação recomendada:**
  1. Em `core/api_client.py`, no patch de `get_candles` (`_apply_stable_api_patch`, linhas 78–96), substitua o retorno `None` por uma exceção específica:
     ```python
     raise AssetNotResolvedError(f"Ativo '{active_name}' não encontrado em OP_code.ACTIVES")
     ```
  2. Se houver cenários legítimos em que a ausência do ativo seja transitória, mantenha o `None` apenas após logar um `warning` explícito com o nome do ativo e a ação esperada (ex.: "resolução pendente; ordem será abortada").
  3. Adicione testes que simulem ativo ausente em `OP_code.ACTIVES` e verifiquem que a exceção é propagada.
- **Resultado esperado:** Falhas de resolução de ativos se tornam visíveis imediatamente, impedindo que estratégias tomem decisões baseadas em dados de candles inexistentes.
- **Risco se não corrigido:** Estratégias recebem `None` como candles, interpretam como ausência de dados e podem tomar decisões erradas (sinal invertido, falso rompimento) ou não detectar que o ativo está inválido.

---

#### #4 — `M5Strategy` usa `estado.nome` sem normalização ou validação
- **Prioridade:** P1 (ALTO)
- **Implementação recomendada:**
  1. Em `strategies/m5_institutional.py`, no ponto em que `estado.nome` é usado para compra (linhas 316, 376), normalize o valor:
     ```python
     ativo = str(estado.nome).strip().upper()
     ```
  2. Antes de chamar `self.client.buy(ativo, ...)`, valide o nome contra a lista de ativos disponíveis ou contra `OP_code.ACTIVES`. Exemplo:
     ```python
     if ativo not in OP_code.ACTIVES:
         self.client.inject_asset_into_constants(ativo)
     if ativo not in OP_code.ACTIVES:
         raise ValueError(f"Ativo '{ativo}' inválido para envio de ordem")
     ```
  3. Se `estado.nome` for propagado por `worker.py` (linhas 56, 65), garanta que o worker também envie o nome já normalizado para reduzir duplicação.
- **Resultado esperado:** Apenas nomes de ativos limpos e validados são repassados para o `IQClient.buy`, eliminando erros por espaços, caixa baixa ou digitação.
- **Risco se não corrigido:** Nomes como `"eurusd-otc"`, `" EURUSD-OTC"` ou `"EURUSDO-TC"` chegam intactos ao wrapper e podem falhar na corretora, gerando ordens perdidas ou recusadas em horários críticos de alta frequência.

---

## 4. Definições de Severidade

| Severidade | Definição |
|------------|-----------|
| **CRÍTICO** | Pode causar falha de execução de ordens, perda financeira direta ou comportamento indefinido do sistema em produção. Requer correção imediata. |
| **ALTO** | Pode levar a ordens silenciosamente rejeitadas, ativos operados incorretamente ou dificultar a detecção de falhas. Deve ser corrigido antes do próximo deploy. |
| **MÉDIO** | Reduz a robustez ou a cobertura de validação, mas possui caminhos alternativos ou impacto limitado. Recomenda-se correção no curto prazo. |
| **BAIXO** | Débito técnico ou fragilidade que não afeta diretamente o comportamento atual, mas pode quebrar com atualizações futuras. Planejar correção. |

---

## 5. Conclusão

O risco mais grave identificado é a **falta de validação unificada do identificador do ativo no momento da ordem**. A `stable_api` da IQ Option é rígida: ela exige uma chave string presente em `OP_code.ACTIVES`. O código do robô já possui as ferramentas para garantir essa pré-condição (`inject_asset_into_constants` e `get_valid_otc_assets`), mas elas não são aplicadas de forma consistente em todos os caminhos de execução. Em especial, `IQClient.buy` e `M5Strategy` confiam cegamente em dados que podem vir de configuração antiga, seleção manual do usuário ou reconexão de workers.

Recomenda-se priorizar as seguintes ações:

1. **Unificar a resolução de ativos:** toda ordem deve passar por `inject_asset_into_constants` e pela verificação `ativo in OP_code.ACTIVES` antes de `api.buy`.
2. **Eliminar silenciamentos:** transformar retornos `None` do patch de `get_candles` em exceções ou warnings acionáveis.
3. **Normalizar nomes na estratégia:** `estado.nome` deve ser tratado com `strip().upper()` e validado antes do disparo.
4. **Tornar a validação de `get_valid_otc_assets` obrigatória** para qualquer lista final de ativos, independentemente de ela ter vindo de configuração salva, seleção automática ou seleção manual.
5. **Fixar a versão da `iqoptionapi`** em `requirements.txt` e adicionar testes automatizados que garantam que os monkey patches ainda se aplicam após upgrades.

Com essas correções, a classe de defeitos relacionada a IDs de moedas/atividades na IQ Option API pode ser eliminada, aumentando a confiabilidade do robô em operação de alta frequência.

---

*Relatório gerado para a Ferment run `019f239e-1ea7-7599-b965-e100f9269bf2`, fase `phase-2`, step `step-1`.*
