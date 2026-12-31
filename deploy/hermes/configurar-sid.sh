#!/usr/bin/env bash
# Prepara no Hermes o agente da SID (perfil myfinance-sid), copiado do myfinance-extrator.
#
#   bash configurar-sid.sh [contêiner]
#
# Corre na VPS, fora do contêiner. Não altera nem reinicia os outros perfis e não abre nada para a internet.
# Pode ser repetido. Nunca mostra a chave.
# Conferido no Hermes 0.22.5.
set -euo pipefail

ORIGEM=myfinance-extrator
PERFIL=myfinance-sid
PORTA=8650

erro() { echo "ERRO: $*" >&2; exit 1; }
passo() { echo; echo "== $*"; }

command -v docker >/dev/null || erro "não encontrei o docker. Corra na VPS, fora do contêiner."
C=${1:-}
if [ -z "$C" ]; then
    # O contêiner certo é o que tem o perfil de origem.
    for c in $(docker ps --format '{{.Names}}'); do
        if docker exec "$c" sh -c "test -d \"\${HERMES_HOME:-/opt/data}/profiles/$ORIGEM\"" 2>/dev/null; then
            [ -z "$C" ] || erro "há mais de um contêiner com o perfil $ORIGEM ($C e $c). Indique qual: bash $0 NOME"
            C=$c
        fi
    done
fi
[ -n "$C" ] || erro "nenhum contêiner ligado tem o perfil $ORIGEM."

DADOS=$(docker exec "$C" sh -c 'echo "${HERMES_HOME:-/opt/data}"')
P=$DADOS/profiles/$PERFIL
REDE=$(docker inspect -f '{{.HostConfig.NetworkMode}}' "$C")
h() { docker exec "$C" hermes "$@"; }
hp() { h -p "$PERFIL" "$@"; }
dentro() { docker exec -i "$C" sh -s -- "$@"; }
sem_chave() {
    docker exec "$C" curl -s -o /dev/null -m 10 -w '%{http_code}' -H 'Content-Type: application/json' -d '{}' \
        "http://127.0.0.1:$1/v1/chat/completions" || true
}
echo "Contêiner: $C   Rede: $REDE   Dados: $DADOS"

passo "1. Perfil $PERFIL"
docker exec "$C" test -d "$DADOS/profiles/$ORIGEM" || erro "o perfil $ORIGEM não existe em $C."
if docker exec "$C" test -d "$P"; then
    echo "Já existe: mantenho."
else
    h profile create "$PERFIL" --clone-from "$ORIGEM" >/dev/null
    echo "Criado a partir de $ORIGEM, sem os canais de conversa dele."
fi

passo "2. Limites"
{
    # Só as skills. Sem terminal, arquivos, navegador ou servidores MCP.
    hp config set platform_toolsets.api_server '["skills","no_mcp"]'
    # Sem memória interna: ela é do perfil, comum a todos os usuários do MyFinance.
    hp config set memory.memory_enabled false
    hp config set memory.user_profile_enabled false
    # Mudanças nas skills esperam aprovação.
    hp config set skills.write_approval true
} >/dev/null
hp config unset mcp_servers >/dev/null 2>&1 || true
echo "Só ferramentas de skills, sem memória partilhada, mudanças nas skills com aprovação."

passo "3. Acesso ao banco"
dentro "$P" <<'E'
f=$1/.env
nomes=$(grep -oE '^(export +)?[A-Za-z0-9_]+=' "$f" 2>/dev/null | sed -E 's/^export +//; s/=$//' |
    grep -iE 'DATABASE|POSTGRES|^PG|NEON|SUPABASE|MYSQL|(^|_)DB(_|$)' || true)
nomes="$nomes $(grep -E '=.*(postgres(ql)?|mysql)://' "$f" 2>/dev/null | sed -E 's/^export +//; s/=.*//' || true)"
for n in $nomes; do
    grep -q -E "^(export +)?$n=" "$f" || continue
    # cat mantém o dono e as permissões do arquivo.
    grep -v -E "^(export +)?$n=" "$f" > "$f.novo" || true
    cat "$f.novo" > "$f"
    rm -f "$f.novo"
    echo "Retirei $n deste perfil. O original mantém."
done
achados=$(grep -rlE '(postgres(ql)?|mysql)://[^ ]+:[^ ]+@' "$1/skills" "$1/SOUL.md" "$1/config.yaml" "$1/memories" 2>/dev/null || true)
if [ -n "$achados" ]; then
    echo "ATENÇÃO: há uma senha de banco escrita nestes arquivos. Retire-a antes de continuar:"
    echo "$achados"
    exit 3
fi
echo "Nenhuma senha de banco encontrada neste perfil."
E

passo "4. Chave"
dentro "$P" "$PERFIL" <<'E'
if grep -qE '^API_SERVER_KEY=.{32,}' "$1/.env" 2>/dev/null; then
    echo "Já existe: mantenho."
else
    hermes -p "$2" config set API_SERVER_KEY "$(od -An -tx1 -N32 /dev/urandom | tr -d ' \n')" >/dev/null
    echo "Criada."
fi
E

passo "5. Servidor"
if ! hp config get gateway.standalone 2>/dev/null | grep -qi true &&
    [ "$(sem_chave "8642/p/$ORIGEM")" = 401 ]; then
    # A API do Hermes já está ligada: o gateway comum atende este perfil em /p/.
    CAMINHO=/p/$PERFIL
    PORTA=8642
    echo "Uso a API que o Hermes já tem ligada."
else
    # Gateway só deste perfil. Evita reiniciar os outros e ligar a API do perfil default, que tem terminal.
    CAMINHO=
    {
        hp config set gateway.standalone true
        hp config set API_SERVER_ENABLED true
        hp config set API_SERVER_PORT "$PORTA"
        # Fora da rede do host, 127.0.0.1 só seria visível dentro do contêiner.
        [ "$REDE" = host ] || hp config set API_SERVER_HOST 0.0.0.0
    } >/dev/null
    echo "Ligo um gateway só para a SID, na porta $PORTA."
    for _ in $(seq 8); do
        # O gateway comum pode demorar até 30 segundos a largar o perfil.
        hp gateway start >/dev/null 2>&1 && break
        sleep 5
    done
fi

passo "6. Teste"
ok=
for _ in $(seq 20); do
    ok=$(dentro "$P" "http://127.0.0.1:$PORTA$CAMINHO" <<'E'
k=$(sed -nE 's/^API_SERVER_KEY=//p' "$1/.env" | tr -d "\"'")
printf 'header = "Authorization: Bearer %s"\n' "$k" |
    curl -s -m 90 -K - -o /tmp/sid-teste -w '%{http_code}' -H 'Content-Type: application/json' "$2/v1/chat/completions" \
        -d '{"model":"hermes-agent","messages":[{"role":"user","content":"Responda só com a palavra: pronto"}]}'
E
    ) || true
    # O Hermes responde 200 mesmo quando o modelo falha, com o erro no lugar da resposta.
    if [ "$ok" = 200 ] && docker exec "$C" grep -qE '"finish_reason": *"error"' /tmp/sid-teste; then
        ok=modelo
    fi
    [ "$ok" = 200 ] && break
    case $ok in 000|404|401) sleep 3 ;; *) break ;; esac
done
if [ "$ok" = 200 ]; then
    echo "A SID respondeu."
else
    echo "Não respondeu (código $ok):"
    docker exec "$C" head -c 700 /tmp/sid-teste 2>/dev/null || true
    echo
    [ "$ok" = modelo ] && echo "O modelo de IA deste perfil não responde. Troque-o com modelo-sid.sh."
fi
docker exec "$C" rm -f /tmp/sid-teste
recusa=$(sem_chave "$PORTA$CAMINHO")
[ "$recusa" = 401 ] && echo "Sem a chave, recusa." || echo "ATENÇÃO: sem a chave respondeu $recusa, e devia ser 401."

passo "Resumo: pode colar no chat, não tem segredos"
echo "contêiner=$C rede=$REDE porta=$PORTA caminho=${CAMINHO:-/} teste=$ok sem_chave=$recusa"
docker ps --format '{{.Names}} | {{.Image}} | {{.Ports}}' | grep -E "^$C \||:(80|443)->" || true
(ss -ltnpH '( sport = :80 or sport = :443 )' 2>/dev/null || true) | awk '{print "web:", $4, $6}'
[ "$ok" = 200 ] || exit 1
