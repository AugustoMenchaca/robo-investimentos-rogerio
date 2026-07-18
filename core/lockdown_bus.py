"""
core/lockdown_bus.py — Shared Memory Atomic Lockdown Bus (v1.0)

Padrão: Hudson River Trading — Single-Writer/Multi-Reader sem lock.
Arquitetura: Layout de memória fixo (16 bytes) mapeado diretamente no address space
             de cada processo via multiprocessing.shared_memory (Python 3.8+).

Comparativo de Latência:
  multiprocessing.Manager  →  500µs – 2ms por acesso (IPC via socket + pickle)
  multiprocessing.Value    →  ~5µs (wrapper ctypes + kernel lock)
  shared_memory uint8      →  <100ns (acesso direto à memória, sem syscall)

Layout do Bloco de Memória (16 bytes):
  [Byte 0] : lockdown_global  (uint8: 0=False, 1=True)
  [Byte 1] : reserved_1
  [Bytes 2-5] : reserved (future: global PnL float32)
  [Bytes 6-15]: reserved (future: expansion)
"""

from multiprocessing import shared_memory
import logging

logger = logging.getLogger("rogerio_m5")

SHBLOCK_NAME = "rogerio_hft_bus_v1"
SHBLOCK_SIZE = 16  # 16 bytes: suficiente para flags e futura expansão

OFFSET_LOCKDOWN = 0  # Byte 0: lockdown global


class LockdownBus:
    """
    Bus de comunicação de baixíssima latência entre workers (processos).

    Uso no processo principal (main.py):
        bus = LockdownBus(create=True)
        # ... ao encerrar:
        bus.cleanup()

    Uso nos workers (worker.py):
        bus = LockdownBus(create=False)
        if bus.lockdown: ...
    """

    def __init__(self, create: bool = False):
        self._shm = None
        try:
            if create:
                try:
                    # Tenta criar o bloco de memória compartilhada
                    self._shm = shared_memory.SharedMemory(
                        name=SHBLOCK_NAME, create=True, size=SHBLOCK_SIZE
                    )
                    # Inicializa todos os bytes com zero (estado limpo)
                    for i in range(SHBLOCK_SIZE):
                        self._shm.buf[i] = 0
                    logger.info("🧠 [LOCKDOWN BUS] Shared Memory criada com sucesso.")
                except FileExistsError:
                    # Bloco já existe (reinício do processo master): abre sem recriar
                    self._shm = shared_memory.SharedMemory(
                        name=SHBLOCK_NAME, create=False, size=SHBLOCK_SIZE
                    )
                    self._shm.buf[OFFSET_LOCKDOWN] = 0  # Reseta o lockdown no reinício
                    logger.info("🧠 [LOCKDOWN BUS] Shared Memory existente reutilizada (reinício limpo).")
            else:
                # Worker: abre bloco existente (criado pelo master)
                self._shm = shared_memory.SharedMemory(
                    name=SHBLOCK_NAME, create=False, size=SHBLOCK_SIZE
                )
        except Exception as exc:
            # Fallback gracioso: se shared_memory falhar (permissão, SO antigo),
            # o sistema continua operando com degradação mínima via atributo de instância.
            logger.warning(
                f"⚠️ [LOCKDOWN BUS] Falha ao inicializar Shared Memory: {exc}. "
                f"Operando em modo de fallback (sem Bus)."
            )
            self._shm = None
        
        # Fallback local para o caso de shared_memory não estar disponível
        self._fallback_lockdown: bool = False

    @property
    def lockdown(self) -> bool:
        """
        Leitura atômica do flag de lockdown global.
        Acesso uint8 em x86/x64 é naturalmente atômico (garantido pelo ISA).
        """
        if self._shm is None:
            return self._fallback_lockdown
        return bool(self._shm.buf[OFFSET_LOCKDOWN])

    @lockdown.setter
    def lockdown(self, value: bool):
        """
        Escrita atômica do flag de lockdown global.
        Single-Writer pattern: apenas o worker que detectou a perda escreve True.
        O master (main.py) lê para atualizar o painel.
        """
        if self._shm is None:
            self._fallback_lockdown = value
            return
        self._shm.buf[OFFSET_LOCKDOWN] = 1 if value else 0

    def cleanup(self):
        """
        Libera e destrói o bloco de memória compartilhada.
        Deve ser chamado APENAS pelo processo master no finally do main().
        """
        if self._shm is None:
            return
        try:
            self._shm.close()
            self._shm.unlink()
            logger.info("🧠 [LOCKDOWN BUS] Shared Memory liberada com sucesso.")
        except Exception as exc:
            logger.debug(f"⚠️ [LOCKDOWN BUS] Erro ao liberar Shared Memory: {exc}")

    def close(self):
        """
        Fecha o handle local sem destruir o bloco.
        Deve ser chamado pelos workers ao encerrar (não pelo master).
        """
        if self._shm is None:
            return
        try:
            self._shm.close()
        except Exception:
            pass
