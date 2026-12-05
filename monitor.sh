#!/bin/bash
# Мониторинг загрузки сервера во время стресс-теста LiveKit.
# Запуск на сервере В ОТДЕЛЬНОМ терминале: bash monitor.sh [интервал_сек]
# Остановка: Ctrl+C. Всё пишется в ~/stress-monitor-<дата>.log — разбор после теста.

INTERVAL="${1:-5}"
LOG="$HOME/stress-monitor-$(date +%Y%m%d-%H%M%S).log"

# сетевой интерфейс по умолчанию (для трафика)
IFACE=$(ip route | awk '/default/ {print $5; exit}')

echo "Лог: $LOG (интервал ${INTERVAL}s, остановка Ctrl+C)"
echo "time,participants,tracks,lk_cpu,lk_mem,load1,tx_mbps" | tee -a "$LOG"

while true; do
  ts=$(date +%H:%M:%S)
  m=$(curl -s --max-time 2 localhost:6789/metrics)
  parts=$(echo "$m" | awk '/^livekit_participant_total/ {s+=$2} END {print s+0}')
  tracks=$(echo "$m" | awk '/^livekit_track_total/ {s+=$2} END {print s+0}')

  stats=$(docker stats --no-stream --format '{{.Name}} {{.CPUPerc}} {{.MemUsage}}' 2>/dev/null | grep livekit)
  cpu=$(echo "$stats" | awk '{print $2}')
  mem=$(echo "$stats" | awk '{print $3}')

  load=$(cut -d' ' -f1 /proc/loadavg)

  tx1=$(cat "/sys/class/net/$IFACE/statistics/tx_bytes" 2>/dev/null || echo 0)
  sleep 1
  tx2=$(cat "/sys/class/net/$IFACE/statistics/tx_bytes" 2>/dev/null || echo 0)
  txmbps=$(( (tx2 - tx1) * 8 / 1000000 ))

  echo "$ts,$parts,$tracks,$cpu,$mem,$load,$txmbps" | tee -a "$LOG"
  sleep "$INTERVAL"
done
