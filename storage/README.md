## RustFS в Kubernetes

Развёртывание использует официальный образ `rustfs/rustfs:1.0.1`, Service `rustfs:9000` внутри `lab-data` и отдельный PVC. Четыре каталога на PVC служат четырьмя дисками для `EC:2`, как в лабораторной № 2. Зависимость от одного локального диска сохраняется, поэтому эта схема не обеспечивает высокую доступность при отказе узла. Проверка разных физических дисков отключена для этой локальной схемы.

Команды выполняются из корня репозитория. Подставьте имя своего локального kube-контекста, путь к CSV и пути к учётным данным. Прежний RustFS должен работать на `127.0.0.1:9000`; данные новой инсталляции передаются через отдельный localhost port-forward и Service.

```bash
ctx=$(kubectl config current-context)
mkdir -p runtime/storage
kubectl --context "$ctx" apply -f storage/rustfs.yaml
python storage/secret.py --context "$ctx" --credentials runtime/storage/credentials.json
kubectl --context "$ctx" -n lab-data rollout status deployment/rustfs --timeout=300s
kubectl --context "$ctx" -n lab-data port-forward --address 127.0.0.1 svc/rustfs 19000:9000
```

Из другого терминала, после подготовки `runtime/shards` скриптом `compute/prepare.py`:

```bash
python compute/prepare.py /path/to/it_vacancies_2024.csv runtime/shards --parts 4
python storage/migrate.py --source-credentials /path/to/old-rustfs-credentials.json \
  --dest-credentials runtime/storage/credentials.json --parts runtime/shards \
  --runtime runtime/storage --output runtime/storage/migration.json
```

Миграция переносит исходный CSV и 1 000 ранее выбранных JSON из `it-vacancies`, проверяет SHA-256 исходных и прочитанных из Kubernetes файлов. Тот же CSV доступен по `hh-lake/raw/it_vacancies_2024.csv`. В `hh-lake/parts/` сохраняются четыре части и их манифест. Скрипт проверяет контрольные суммы частей после чтения из S3, а ключ `parts/manifest.json` пишет последним. Ключи доступа создаются локально и хранятся в Secret. Не публикуйте JSON с учётными данными и исходными вакансиями.
