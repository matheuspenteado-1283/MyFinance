#!/usr/bin/env bash
# Troca o modelo de IA do agente da SID (perfil myfinance-sid) e confirma que ele responde.
#
#   bash modelo-sid.sh [modelo]
#
# Sem indicar um modelo, experimenta os que os outros perfis já usam no mesmo fornecedor e fica com o primeiro que
# responder. Se nenhum responder, repõe o que estava. Só altera o perfil myfinance-sid e não reinicia nada.
# Corre na VPS, fora do contêiner. Cada teste gasta alguns tokens. Nunca mostra chaves.
set -euo pipefail

PERFIL=myfinance-sid
erro() { echo "ERRO: $*" >&2; exit 1; }
command -v docker >/dev/null || erro "não encontrei o docker. Corra na VPS, fora do contêiner."

C=
for c in $(docker ps --format '{{.Names}}'); do
    if docker exec "$c" sh -c "test -d \"\${HERMES_HOME:-/opt/data}/profiles/$PERFIL\"" 2>/dev/null; then
        C=$c
        break
    fi
done
[ -n "$C" ] || erro "nenhum contêiner ligado tem o perfil $PERFIL."
DADOS=$(docker exec "$C" sh -c 'echo "${HERMES_HOME:-/opt/data}"')
ler() { docker exec "$C" hermes -p "$1" config get "$2" 2>/dev/null | tail -1 | tr -d "\"' \r" || true; }
usar() { docker exec "$C" hermes -p "$PERFIL" config set model.default "$1" >/dev/null; }

# O mesmo caminho do MyFinance. O Hermes responde 200 mesmo quando o modelo falha: o que conta é o finish_reason.
testar() {
    docker exec -i "$C" sh -s -- "$DADOS/profiles/$PERFIL/.env" "$PERFIL" <<'F'
k=$(sed -nE 's/^API_SERVER_KEY=//p' "$1" | tr -d "\"'")
p=$(sed -nE 's/^API_SERVER_PORT=//p' "$1" | tr -d "\"'")
[ -n "$p" ] && url=http://127.0.0.1:$p || url=http://127.0.0.1:8642/p/$2
printf 'header = "Authorization: Bearer %s"\n' "$k" |
    curl -s -m 90 -K - -H 'Content-Type: application/json' "$url/v1/chat/completions" \
        -d '{"model":"hermes-agent","messages":[{"role":"user","content":"Responda só com a palavra: pronto"}]}'
F
}
respondeu() { echo "$1" | grep -qE '"finish_reason": *"stop"'; }

ANTES=$(ler "$PERFIL" model.default)
FORNECEDOR=$(ler "$PERFIL" model.provider)
echo "Agora: ${ANTES:-?}   Fornecedor: ${FORNECEDOR:-?}"

if [ -n "${1:-}" ]; then
    LISTA=$1
else
    r=$(testar || true)
    if respondeu "$r"; then
        echo "O modelo atual responde. Não mudo nada."
        echo "Resumo: modelo=$ANTES fornecedor=$FORNECEDOR teste=ok"
        exit 0
    fi
    LISTA=$(
        for p in default $(docker exec "$C" ls "$DADOS/profiles"); do
            [ "$p" != "$PERFIL" ] && [ "$(ler "$p" model.provider)" = "$FORNECEDOR" ] || continue
            ler "$p" model.default
        done | grep -vxF -- "$ANTES" | sort -ruV
    )
    [ -n "$LISTA" ] || erro "nenhum outro perfil usa outro modelo de $FORNECEDOR. Indique um: bash $0 NOME-DO-MODELO"
fi

trap 'usar "$ANTES"; echo; echo "Interrompido: repus $ANTES."; exit 1' INT TERM
for m in $LISTA; do
    printf 'A experimentar %s... ' "$m"
    usar "$m"
    r=$(testar || true)
    if respondeu "$r"; then
        echo "respondeu."
        echo "Resumo: modelo=$m antes=$ANTES fornecedor=$FORNECEDOR teste=ok"
        exit 0
    fi
    echo "não serve."
    motivo=$(echo "$r" | sed -nE 's/.*"error": *"([^"]*)".*/\1/p' | head -1)
    echo "   ${motivo:-$(echo "$r" | tr '\n' ' ' | cut -c1-300)}"
done
usar "$ANTES"
echo "Resumo: modelo=$ANTES (reposto) fornecedor=$FORNECEDOR teste=falhou"
exit 1
