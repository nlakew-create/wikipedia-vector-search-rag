#!/usr/bin/env bash
# Regenerate every result file in results/ and every chart in docs/ that
# the README uses, from the database built by scripts/setup.sh.
# Each experiment creates and drops its own tables; the main tables are
# only read (demo_transactions.py adds one temporary article and removes it).
#   bash scripts/run_experiments.sh          # about 26 minutes
#   bash scripts/run_experiments.sh --quick  # skip the 17-minute filter
#                                            # experiment, and run the bug
#                                            # repros on this version only
set -euo pipefail
cd "$(dirname "$0")/.."

quick=false
if [ "${1:-}" = "--quick" ]; then quick=true; fi

stage_start=$SECONDS
step() { echo; echo "==> $1  (at $((SECONDS - stage_start)) s)"; }

root_sql() {
    docker compose exec -T mariadb sh -c \
        'MYSQL_PWD="$MARIADB_ROOT_PASSWORD" exec mariadb -uroot "$MARIADB_DATABASE" "$@"' sh "$@"
}

restore_cache() {
    # The saved value crosses stdin as data, and the SQL text stays fixed.
    printf '%s\n' "$cache" | root_sql --local-infile=1 -e "
        CREATE TEMPORARY TABLE saved_cache (bytes BIGINT UNSIGNED NOT NULL);
        LOAD DATA LOCAL INFILE '/dev/stdin' INTO TABLE saved_cache;
        SELECT bytes INTO @saved_cache FROM saved_cache;
        SET GLOBAL mhnsw_max_cache_size = @saved_cache;
    "
}

step "Vector index health (index vs exact)"
python src/check_vector_index.py

step "Evaluation: 4 search methods, 102 questions"
python src/evaluate_search.py
python src/bootstrap_ci.py

step "Fast path vs joined vs exact"
python src/measure_fast_path.py

step "Index settings: M x 3 builds x ef_search"
python src/experiment_index_params.py

step "Cache size: 16 MB (MariaDB default) vs 64 MB (compose.yaml)"
cache=$(root_sql -N -e 'SELECT @@mhnsw_max_cache_size' | tr -d '\r')
trap restore_cache EXIT
root_sql -e 'SET GLOBAL mhnsw_max_cache_size = 16777216'
python src/experiment_index_params.py --m 8 16 32 --builds 1 --tag cache16
root_sql -e 'SET GLOBAL mhnsw_max_cache_size = 67108864'
python src/experiment_index_params.py --m 8 16 32 --builds 1 --tag cache64
restore_cache
trap - EXIT

if [ "$quick" = false ]; then
    step "Filter selectivity (every category and title as a filter)"
    python src/experiment_filter_selectivity.py
fi

step "Embedding models: bge-small vs all-MiniLM-L6-v2"
python src/compare_models.py

step "Transaction and foreign key demo"
python src/demo_transactions.py > results/demo_transactions.txt
cat results/demo_transactions.txt

step "Bug reproductions"
if [ "$quick" = false ]; then
    bash scripts/repro_versions.sh
else
    version=$(root_sql -N -e 'SELECT VERSION()' | cut -d- -f1)
    for script in repro_cascade_vector_index repro_alter_fk_vector_index; do
        root_sql -t --force < "sql/$script.sql" \
            > "results/repro/$version-$script.txt" 2>&1 || true
    done
fi

step "Copy-paste SQL examples (README)"
docker compose exec -T mariadb sh -c \
    'MYSQL_PWD="$MARIADB_PASSWORD" exec mariadb -u"$MARIADB_USER" "$MARIADB_DATABASE" -t' \
    < sql/examples/queries.sql | tee results/example_queries.txt

step "Database size"
bash scripts/db_size.sh | tee results/db_size.txt

step "Charts"
python src/plot_evaluation.py

echo
echo "Done in $((SECONDS - stage_start)) s. Review the changes with: git diff --stat"
