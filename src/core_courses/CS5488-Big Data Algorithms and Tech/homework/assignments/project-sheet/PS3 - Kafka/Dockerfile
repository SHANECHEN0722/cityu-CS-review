FROM ps2-flink:2.2.0

ENV KAFKA_HOME=/usr/local/kafka
ENV PATH="${KAFKA_HOME}/bin:${PATH}"

COPY downloads/kafka_2.13-3.6.0.tgz /tmp/kafka.tgz

RUN tar -xzf /tmp/kafka.tgz -C /usr/local \
    && mv /usr/local/kafka_2.13-3.6.0 /usr/local/kafka \
    && rm /tmp/kafka.tgz

WORKDIR /workspace

CMD ["bash", "-lc", "tail -f /dev/null"]
