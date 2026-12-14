## Локальный кластер

Проверки проведены на одной ARM64 VM в Colima 0.10.3. Ей выделено 4 vCPU, 6 ГиБ RAM и 25 ГиБ для контейнеров. Использованы Docker 29.5.2, k3s `v1.35.0+k3s1` и `kubectl` `v1.35.0`. В гостевой системе Ubuntu 24.04.4 LTS. Службы `traefik` и `servicelb` отключены.

Для повторения обычной установкой Colima выполните следующие команды с установленными `colima`, `docker` и `kubectl`. Переменная `LAB_MOUNT` указывает на каталог, доступный VM, с файлом `host-input/it_vacancies_2024.csv`.

```bash
export LAB_MOUNT=/absolute/path/to/lab
colima start --profile kube-lab --cpu 4 --memory 6 --disk 25 \
  --vm-type vz --mount-type virtiofs --mount "$LAB_MOUNT:w" --ssh-config=false \
  --template=false --kubernetes --kubernetes-version v1.35.0+k3s1 \
  --k3s-arg=--disable=traefik,servicelb
kubectl --context colima-kube-lab get nodes
kubectl --context colima-kube-lab -n kube-system rollout status deploy/coredns
kubectl --context colima-kube-lab -n kube-system rollout status deploy/local-path-provisioner
```

В опыте после установки штатная служба k3s не запустилась. Использованы тот же бинарный файл и уже загруженные Colima образы. Состояние учебного кластера хранится в отдельном каталоге внутри VM. Команда, которой запущен фактический кластер:

```bash
colima ssh --profile kube-lab -- sudo systemctl stop k3s
colima ssh --profile kube-lab -- sudo /usr/local/bin/k3s server \
  --docker --bind-address=0.0.0.0 --https-listen-port=16443 \
  --disable=traefik,servicelb --flannel-iface=eth0 \
  --write-kubeconfig=/tmp/kube-lab.yaml --write-kubeconfig-mode=0600 \
  --data-dir=/var/lib/kube-lab
```

Второй терминал получает TLS-конфигурацию через SSH. Внутри VM API слушает приватный интерфейс для ClusterIP `kubernetes`. Проброс порта на macOS ограничен loopback. Указанный `cancel` нужен, если Colima уже создала автоматический проброс со всех интерфейсов. Совпадение строки `server` и слушателя проверено в `logs/scheduling/cluster.txt`.

```bash
ssh_cfg="$HOME/.colima/_lima/colima-kube-lab/ssh.config"
ssh -F "$ssh_cfg" -O cancel -L '0.0.0.0:16443:[::]:16443' lima-colima-kube-lab
ssh -F "$ssh_cfg" -O forward -L '127.0.0.1:16443:127.0.0.1:16443' lima-colima-kube-lab
umask 077
export KUBECONFIG="$LAB_MOUNT/kube-lab.yaml"
colima ssh --profile kube-lab -- sudo cat /tmp/kube-lab.yaml > "$KUBECONFIG"
kubectl get --raw=/readyz
```

Храните этот файл kubeconfig локально. Он содержит клиентский ключ.

## Проверки планировщика

Из корня репозитория запустите `bash scheduling/verify.sh` с настроенным `KUBECONFIG`. Поддерживаются режимы `cpu`, `priority` и `quota`. Каждый опыт с нуля создаёт отдельное пространство имён. Лимит памяти каждого демонстрационного Pod составляет 32 МиБ. Контейнеры почти не расходуют CPU: планировщик допускает их по `requests.cpu`.

- В опыте CPU первый Job резервирует 3 vCPU на узле с 4 vCPU. Pod второго Job просит 2 vCPU и остаётся `Pending`. После освобождения резерва он завершается.
- В опыте приоритетов `lab-low` с приоритетом −20 резервирует 3 vCPU. `lab-high` с приоритетом −10 вытесняет Pod с меньшим приоритетом, чтобы освободить 2 vCPU. Оба класса ниже обычного приоритета 0, поэтому независимые Pod приложения не вытесняются этим опытом.
- Квота в `lab-quota` ограничивает суммарные requests и limits по CPU значением 600m. После выделения 400m первому Pod создание второго Pod на 400m отклоняет admission-контроль. Job остаётся созданным, а его событие показывает `FailedCreate`. После удаления первого Job второй запускается и завершается.

Для повторного опыта удалите созданные ранее namespaces `lab-cpu-wait`, `lab-priority`, `lab-quota` и PriorityClass `lab-low`, `lab-high`. Эти ресурсы используются только опытами из данного каталога.
