FROM mambaorg/micromamba:1.5.10

LABEL org.opencontainers.image.title="DrugSkills (cadd-agent-kit)" \
      org.opencontainers.image.description="Harness-agnostic CADD MCP server, JSON CLI, and Open Agent Skills with RDKit, OpenBabel, and AutoDock Vina"

USER root
WORKDIR /opt/DrugSkills

COPY env/environment.yml /tmp/environment.yml
RUN micromamba create -y -n drugskills -f /tmp/environment.yml && \
    micromamba clean --all --yes

COPY . /opt/DrugSkills
RUN micromamba run -n drugskills pip install --no-deps --no-build-isolation -e /opt/DrugSkills

ENV PATH="/opt/conda/envs/drugskills/bin:${PATH}"
ENV CADD_KIT_PROFILES_DIR="/opt/DrugSkills/configs/profiles"

ENTRYPOINT ["cadd-mcp"]
