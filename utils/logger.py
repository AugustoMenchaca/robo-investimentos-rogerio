import logging
import sys

def setup_logger(name: str, log_file: str = "relatorio_m5.txt"):
    logger = logging.getLogger(name)
    
    # Se o logger já tiver handlers, não adiciona novamente (Singleton pattern)
    if logger.handlers:
        return logger

    logger.setLevel(logging.DEBUG)

    # Formatação limpa para o console e detalhada para o arquivo
    formatter = logging.Formatter("[%(asctime)s] %(message)s", datefmt="%H:%M:%S")

    # Console: Apenas INFO ou superior (Remove poluição de DEBUG/Latência)
    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setFormatter(formatter)
    console_handler.setLevel(logging.INFO)

    # Arquivo: Tudo (DEBUG para auditoria posterior)
    file_handler = logging.FileHandler(log_file, encoding="utf-8")
    file_handler.setFormatter(formatter)
    file_handler.setLevel(logging.DEBUG)

    # Adiciona handlers ao logger específico do robô
    logger.addHandler(console_handler)
    logger.addHandler(file_handler)

    # Bloquear propagação para o root logger que pode estar em modo DEBUG
    logger.propagate = False

    # Silenciar logs internos extremamente ruidosos
    logging.getLogger("iqoptionapi").setLevel(logging.CRITICAL)
    logging.getLogger("urllib3").setLevel(logging.CRITICAL)
    logging.getLogger().setLevel(logging.CRITICAL)

    return logger
