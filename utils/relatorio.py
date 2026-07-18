import os

def gerar_relatorio(ativos):
    print("\n" + "="*60)
    print(" 📊 RELATÓRIO DO CAFÉ DA MANHÃ (AUDITORIA HFT)")
    print("="*60)
    
    total_wins = 0
    total_mg_wins = 0
    total_losses = 0
    total_virtual_wins = 0
    
    for ativo in ativos:
        nome_seguro = ativo.replace('/', '_')
        log_file = os.path.join("logs", f"log_{nome_seguro}.txt")
        wins = 0
        mg_wins = 0
        losses = 0
        virtual_wins = 0
        
        if os.path.exists(log_file):
            with open(log_file, 'r', encoding='utf-8') as f:
                for linha in f:
                    if "✅ WIN V8!" in linha:
                        wins += 1
                    elif "✅ WIN MG V9!" in linha:
                        mg_wins += 1
                    elif "🚨 LOCKDOWN ATIVADO" in linha:
                        losses += 1
                    elif "🧪 WIN Virtual!" in linha:
                        virtual_wins += 1
                        
            total_wins += wins
            total_mg_wins += mg_wins
            total_losses += losses
            total_virtual_wins += virtual_wins
            
            print(f" 🪙 {ativo:12s} | Wins: {wins} | Wins MG: {mg_wins} | Loss/Lockdown: {losses} | Virtuais: {virtual_wins}")
        else:
            print(f" 🪙 {ativo:12s} | Sem dados registrados.")
            
    print("-" * 60)
    total_trades = total_wins + total_mg_wins + total_losses
    taxa_acerto = ((total_wins + total_mg_wins) / total_trades * 100) if total_trades > 0 else 0.0
    print(f" 📈 Total Operações Reais: {total_trades}")
    print(f" 🎯 Taxa de Acerto (C/ MG): {taxa_acerto:.2f}%")
    print(f" 🧪 Total Recuperações Virtuais: {total_virtual_wins}")
    print("="*60 + "\n")
