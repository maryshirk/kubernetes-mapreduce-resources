## Локальный кластер

Эксперименты проведены в отдельном профиле Colima на macOS ARM64. Установка кластера, проверка CoreDNS и запуск k3s вручную при сбое службы описаны в [scheduling/README.md](scheduling/README.md). Для расчёта понадобятся Docker CLI, kubectl, Python 3 и исходный CSV из ДЗ № 3. Следующие команды запускаются из корня репозитория.

```bash
input_dir="$LAB_MOUNT/host-input"
docker --context colima-kube-lab build -t vacancy-pairs:lab compute
kubectl create namespace lab-data --dry-run=client -o yaml | kubectl apply -f -
python3 compute/single.py --csv-host-path "$input_dir/it_vacancies_2024.csv" \
  --logs runtime/single
```

Скрипт `single.py` последовательно запускает опыт с малым лимитом, измерение пика и проверку подобранного лимита. Для повторного запуска используйте отдельное пространство или удалите созданные этим скриптом Job `pairs-oom`, `pairs-measure` и `pairs-tuned` в `lab-data`.

## RustFS и параллельный расчёт

```bash
python3 compute/prepare.py "$input_dir/it_vacancies_2024.csv" runtime/shards --parts 4
python3 -m pip install -r compute/requirements.txt
```

Перенос объектов и запуск RustFS описаны в [storage/README.md](storage/README.md). После готовности CoreDNS, RustFS и загрузки частей запустите задачи.

```bash
python3 compute/parallel.py --run-id lab-final --logs runtime/parallel
```

Сценарий ждёт четыре завершённых индекса, затем запускает объединение. Для повторения создайте новый `--run-id` и удалите предыдущие `pairs-map` и `pairs-reduce` в `lab-data`.

## Планирование и квота

```bash
docker --context colima-kube-lab pull busybox:1.37.0
bash scheduling/verify.sh all
```

Скрипт использует выделенные пространства `lab-cpu-wait`, `lab-priority` и `lab-quota`. Манифесты с заявками 3 и 2 CPU рассчитаны на один узел с 4 CPU. Работы с большими заявками планируйте отдельно от измерений памяти. Перед повторным запуском удалите только пространства имён этого эксперимента.
