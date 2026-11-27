FROM eclipse-temurin:17-jdk-jammy AS build

WORKDIR /workspace
COPY gradlew gradle.properties settings.gradle build.gradle ./
COPY gradle/ ./gradle/
RUN chmod +x gradlew
COPY src/ ./src/
RUN ./gradlew --no-daemon --max-workers=1 test bootJar

FROM eclipse-temurin:17-jre-jammy

RUN apt-get update \
    && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --system --gid 10001 guardrail \
    && useradd --system --uid 10001 --gid guardrail --no-create-home guardrail

WORKDIR /app
COPY --from=build --chown=10001:10001 /workspace/build/libs/guardrail-backend.jar app.jar
USER 10001:10001

ENV JAVA_TOOL_OPTIONS="-Xms64m -Xmx256m -XX:MaxMetaspaceSize=128m -XX:ReservedCodeCacheSize=48m -XX:MaxDirectMemorySize=32m -XX:+UseSerialGC -XX:ActiveProcessorCount=1 -XX:+ExitOnOutOfMemoryError -Xss512k"
EXPOSE 8080
ENTRYPOINT ["java", "-jar", "/app/app.jar"]
