ARG baseimage=xinfinorg/xdposchain
ARG tag=v3.0.0-testnet-3
FROM $baseimage:$tag AS client

FROM alpine:3.22
RUN apk add --no-cache bash curl
COPY --from=client /usr/bin/XDC /usr/local/bin/XDC
RUN XDC version | sed -n 's/^Version: */XDC\/v/p' > /version.txt
COPY start.sh /start.sh
COPY bin/ /hive-bin/
RUN chmod +x /start.sh /hive-bin/*
EXPOSE 8545 30303 30303/udp
ENTRYPOINT ["/start.sh"]
