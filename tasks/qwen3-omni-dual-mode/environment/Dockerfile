# SGLang-Omni CI image at fa5ad40e7925f0be63dfc11e8af206a79137c802 (built from docker/Dockerfile; Python 3.12 in /opt/sglang)
FROM zhaochenyang20/sglang-omni@sha256:d4ed7e54a7a2c8a0055c2febc473879b973a9073215032f3a95eaa687a3468ef
USER root
ENV PYTHONDONTWRITEBYTECODE=1 \
    HF_HOME=/opt/omni-assets/huggingface \
    HF_HUB_CACHE=/opt/omni-assets/huggingface/hub \
    HF_HUB_DISABLE_TELEMETRY=1
COPY source.tar.gz assets.json surfaces.json prepare.py restore.py /opt/omni-reference/
RUN /opt/sglang/bin/python3 -I -B /opt/omni-reference/prepare.py source
RUN /opt/sglang/bin/python3 -I -B /opt/omni-reference/prepare.py assets
RUN /opt/sglang/bin/python3 -I -B /opt/omni-reference/prepare.py close
ENV HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 HF_DATASETS_OFFLINE=1 TOKENIZERS_PARALLELISM=false \
    HF_DATASETS_CACHE=/tmp/hf-datasets SEEDTTS_SIM_CACHE_DIR=/opt/omni-assets/speaker_sim \
    SGLANG_OMNI_TORCH_COMPILE_DEFAULT=0 PYTHONPATH=/workspace/sglang-omni
WORKDIR /workspace
ENTRYPOINT []
CMD ["/bin/bash"]
