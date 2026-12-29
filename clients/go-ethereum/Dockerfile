ARG baseimage=ethereum/client-go
ARG tag=stable
FROM $baseimage:$tag AS client

FROM alpine:3.22
RUN apk add --no-cache bash curl
COPY --from=client /usr/local/bin/geth /usr/local/bin/geth
RUN geth version | sed -n 's/^Version: */Geth\/v/p' > /version.txt
COPY genesis.json /genesis.json
COPY start.sh /start.sh
COPY bin/ /hive-bin/
RUN chmod +x /start.sh /hive-bin/*
EXPOSE 8545 8546 8551 30303 30303/udp
ENTRYPOINT ["/start.sh"]
