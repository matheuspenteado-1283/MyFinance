#!/usr/bin/env bash
# Publica por HTTPS a API da SID, e só ela. Correr depois de configurar-sid.sh.
#
#   bash publicar-sid.sh CONTÊINER_DO_HERMES
#
# Usa o Traefik e o endereço que o Hermes já tem. Só o caminho de conversa do perfil myfinance-sid fica acessível:
#
#   internet -> Traefik (HTTPS) -> sid-ponte (nginx, um único caminho) -> Hermes -> perfil myfinance-sid
#
# Pode ser repetido. Nunca mostra a chave. Para retirar da internet: docker rm -f sid-ponte
set -euo pipefail

PERFIL=myfinance-sid
PONTE=sid-ponte
CAMINHO=/p/$PERFIL/v1/chat/completions
PASTA=/opt/sid-ponte

erro() { echo "ERRO: $*" >&2; exit 1; }
passo() { echo; echo "== $*"; }

C=${1:-}
[ -n "$C" ] || erro "indique o contêiner do Hermes: bash $0 NOME"
docker inspect "$C" >/dev/null 2>&1 || erro "não encontrei o contêiner $C. Corra na VPS, fora do contêiner."

etiquetas() { docker inspect -f '{{range $k, $v := .Config.Labels}}{{$k}}={{$v}}{{"\n"}}{{end}}' "$C"; }
interno() {
    docker exec "$C" curl -s -o /dev/null -m 10 -w '%{http_code}' -H 'Content-Type: application/json' -d '{}' \
        "http://127.0.0.1:8642$CAMINHO" || true
}
na_rede() { docker exec "$C" grep -qE ': 00000000:21C2 ' /proc/net/tcp; }

passo "1. Endereço"
REDE=$(docker inspect -f '{{.HostConfig.NetworkMode}}' "$C")
SERVICO=$(etiquetas | sed -n 's/^com\.docker\.compose\.service=//p')
ROTA=$(etiquetas | sed -nE 's/^traefik\.http\.routers\.([^.]+)\.rule=.*Host\(.*/\1/p' | head -1)
[ -n "$ROTA" ] || { etiquetas | cut -d= -f1 | grep -i traefik || true; erro "o Hermes não tem um endereço no Traefik."; }
ENDERECO=$(etiquetas | sed -nE "s/^traefik\.http\.routers\.$ROTA\.rule=[^\`]*\`([^\`]+)\`.*/\1/p")
[ -n "$ENDERECO" ] || erro "não consegui ler o endereço na rota $ROTA."
[ -n "$SERVICO" ] || erro "o contêiner $C não foi criado pelo Docker Compose."
[ "$(interno)" = 401 ] || erro "a API da SID não está pronta. Corra antes o configurar-sid.sh."
echo "$ENDERECO   Rede: $REDE   Serviço: $SERVICO"

passo "2. API visível para a ponte"
if na_rede; then
    echo "Já está."
else
    echo "Preciso reiniciar o Hermes uma vez. Todos os perfis ficam parados cerca de um minuto."
    read -r -p "Posso reiniciar agora? (s/N) " resposta
    case $resposta in s|S|sim|Sim|SIM) ;; *) erro "parei sem alterar nada." ;; esac
    docker exec "$C" hermes config set API_SERVER_HOST 0.0.0.0 >/dev/null
    docker restart "$C" >/dev/null
    for _ in $(seq 60); do
        sleep 3
        [ "$(interno)" = 401 ] && break
    done
    [ "$(interno)" = 401 ] || erro "o Hermes ainda não respondeu. Veja: docker logs --tail 50 $C"
    na_rede || erro "a API continua só dentro do contêiner. Nada foi publicado."
    echo "Reiniciado. A API está visível só na rede interna do Docker."
fi

passo "3. Ponte"
mkdir -p "$PASTA"
cat > "$PASTA/default.conf" <<E
server {
    listen 80;
    server_tokens off;
    # O nome é procurado a cada pedido: o Hermes pode ser recriado com outro IP.
    resolver 127.0.0.11 valid=10s;
    set \$hermes http://$SERVICO:8642;
    client_max_body_size 256k;
    location = $CAMINHO {
        limit_except POST { deny all; }
        proxy_pass \$hermes;
        proxy_read_timeout 120s;
    }
    location / { return 404; }
}
E
# HTTPS e certificado iguais aos da rota que o Hermes já tem.
opcoes=()
while IFS= read -r linha; do
    opcoes+=(--label "${linha/routers.$ROTA./routers.$PONTE.}")
done < <(etiquetas | grep -E "^traefik\.http\.routers\.$ROTA\.(entrypoints|tls)" || true)
docker rm -f "$PONTE" >/dev/null 2>&1 || true
docker run -d --name "$PONTE" --restart unless-stopped --network "$REDE" --memory 64m \
    -v "$PASTA/default.conf:/etc/nginx/conf.d/default.conf:ro" \
    --label traefik.enable=true \
    --label "traefik.docker.network=$REDE" \
    --label "traefik.http.routers.$PONTE.rule=Host(\`$ENDERECO\`) && Path(\`$CAMINHO\`)" \
    --label "traefik.http.routers.$PONTE.priority=100000" \
    --label "traefik.http.routers.$PONTE.service=$PONTE" \
    --label "traefik.http.services.$PONTE.loadbalancer.server.port=80" \
    "${opcoes[@]}" nginx:alpine >/dev/null
echo "Ligada. Só aceita $CAMINHO"

passo "4. Teste pela internet"
URL=https://$ENDERECO$CAMINHO
DADOS=$(docker exec "$C" sh -c 'echo "${HERMES_HOME:-/opt/data}"')
LER_CHAVE="docker exec $C sed -n 's/^API_SERVER_KEY=//p' $DADOS/profiles/$PERFIL/.env"
pedir() { curl -s -o /dev/null -m 100 -w '%{http_code}' -H 'Content-Type: application/json' "$@" "$URL" || true; }
for _ in $(seq 15); do
    recusa=$(pedir -d '{}')
    [ "$recusa" = 401 ] && break
    sleep 3
done
com_a_chave() {
    printf 'header = "Authorization: Bearer %s"\n' "$(eval "$LER_CHAVE" | tr -d "\"'")" |
        curl -s -m 100 -w '\n%{http_code}' -H 'Content-Type: application/json' -K - "$URL" \
            -d '{"model":"hermes-agent","messages":[{"role":"user","content":"Responda só com a palavra: pronto"}]}' || true
}
# 503 é "tente de novo": acontece enquanto o Hermes ainda arranca.
for i in $(seq 20); do
    resposta=$(com_a_chave)
    com_chave=${resposta##*$'\n'}
    [ "$com_chave" = 503 ] || break
    [ "$i" = 1 ] && echo "O Hermes ainda está a arrancar. Espero até 2 minutos."
    sleep 6
done
# O Hermes responde 200 mesmo quando o modelo falha, com o erro no lugar da resposta.
if [ "$com_chave" = 200 ] && echo "$resposta" | grep -qE '"finish_reason": *"error"'; then
    com_chave=modelo
    echo "O modelo de IA do perfil $PERFIL não responde. Troque-o com modelo-sid.sh."
fi
# O perfil default tem terminal: este caminho não pode chegar ao Hermes.
outro=$(curl -s -m 20 -H 'Content-Type: application/json' -d '{}' "https://$ENDERECO/p/default/v1/chat/completions" || true)
case $outro in *API_SERVER_KEY*) fechado=NAO ;; *) fechado=sim ;; esac
echo "Com a chave: $com_chave   Sem a chave: $recusa   Outros perfis fechados: $fechado"

passo "Resumo: pode colar no chat, não tem segredos"
echo "endereço=$ENDERECO rede=$REDE com_chave=$com_chave sem_chave=$recusa outros_fechados=$fechado"
if [ "$com_chave" != 200 ] || [ "$recusa" != 401 ] || [ "$fechado" != sim ]; then
    [ "$com_chave" = 200 ] || echo "resposta: $(echo "${resposta%$'\n'*}" | tr '\n' ' ' | cut -c1-700)"
    exit 1
fi

passo "No Render, em Environment, crie estas duas variáveis"
echo "HERMES_URL      https://$ENDERECO/p/$PERFIL"
echo "HERMES_API_KEY  o valor que este comando mostra (não cole no chat):"
echo
echo "    $LER_CHAVE"
