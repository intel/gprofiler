FROM ubuntu:20.04

# Install Zing
RUN for x in $(seq 1 3); do apt-get update && break; done
RUN for delay in 0 10 30; do \
        sleep "$delay"; \
        if apt-get update --error-on=any; then exit 0; fi; \
    done; \
    exit 1
RUN DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends wget gnupg lsb-core software-properties-common
RUN wget --tries=4 --waitretry=3 --timeout=15 https://assets.azul.com/files/0xB1998361219BD9C9.txt
RUN apt-key add 0xB1998361219BD9C9.txt
RUN apt-add-repository --no-update "deb [arch=amd64] https://repos.azul.com/zing/ubuntu $(lsb_release -sc) main"
RUN for delay in 0 10 30; do \
        sleep "$delay"; \
        if apt-get update --error-on=any; then exit 0; fi; \
    done; \
    exit 1
RUN apt install -y zing-jdk15.0.0
# Verify that we actually have Zing installed as default Java :)
RUN java -version 2>&1 | grep Zing

WORKDIR /app
ADD Fibonacci.java /app
ADD MANIFEST.MF /app
RUN javac Fibonacci.java
RUN jar cvmf MANIFEST.MF Fibonacci.jar *.class
CMD ["sh", "-c", "java -jar Fibonacci.jar"]
