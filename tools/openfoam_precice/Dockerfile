# preCICE and its OpenFOAM adapter, built against the release omsys runs (ADR 0094).
#
# The last stage holds nothing but the libraries. `pixi run openfoam-precice` writes it to a
# folder, which a coupled run mounts into OpenCFD's own run-time image.
FROM opencfd/openfoam-dev@sha256:780d7c1ce9d3d8c46a42ea8455a2652f165463d20f0d86195555359f9a2a042c AS build
ARG PRECICE_COMMIT
ARG ADAPTER_COMMIT
# All of these are Ubuntu's. OpenFOAM's own package source is not needed, and would stop the
# build whenever it is down.
RUN rm /etc/apt/sources.list.d/openfoam.list && apt-get update && apt-get install -y --no-install-recommends \
      ca-certificates cmake g++ git make pkg-config libeigen3-dev libxml2-dev \
      libboost-filesystem-dev libboost-log-dev libboost-program-options-dev \
      libboost-stacktrace-dev libboost-system-dev libboost-test-dev libboost-thread-dev
RUN git init --quiet /src/precice && cd /src/precice \
    && git fetch --quiet --depth=1 https://github.com/precice/precice "$PRECICE_COMMIT" \
    && git checkout --quiet FETCH_HEAD \
    && cmake -S . -B /src/build -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX=/opt/precice \
         -DBUILD_SHARED_LIBS=ON -DBUILD_TESTING=OFF -DPRECICE_FEATURE_MPI_COMMUNICATION=OFF \
         -DPRECICE_FEATURE_PETSC_MAPPING=OFF -DPRECICE_FEATURE_PYTHON_ACTIONS=OFF \
    && cmake --build /src/build --parallel "$(nproc)" && cmake --install /src/build
SHELL ["/bin/bash", "-c"]
RUN git init --quiet /src/adapter && cd /src/adapter \
    && git fetch --quiet --depth=1 https://github.com/precice/openfoam-adapter "$ADAPTER_COMMIT" \
    && git checkout --quiet FETCH_HEAD \
    && source /usr/lib/openfoam/openfoam2512/etc/bashrc \
    && export PKG_CONFIG_PATH=/opt/precice/lib/pkgconfig PRECICE_OPENFOAM_TARGET_DIR=/out \
         LD_LIBRARY_PATH="/opt/precice/lib:$LD_LIBRARY_PATH" WM_NCOMPPROCS="$(nproc)" \
    && mkdir /out && ./Allwmake && test -f /out/libpreciceAdapterFunctionObject.so
# What they need and OpenFOAM's run-time image may lack: Boost and libxml2, with what that needs.
RUN cp /opt/precice/lib/libprecice.so.3 /out/ \
    && ldd /out/libprecice.so.3 | awk '/libboost|libxml2|libicu|liblzma/ {print $3}' \
       | xargs -I{} cp -L {} /out/ \
    && mkdir /out/licenses \
    && cp /src/precice/LICENSE /out/licenses/precice && cp /src/adapter/LICENSE /out/licenses/openfoam-adapter \
    && ls -la /out
FROM scratch
COPY --from=build /out/ /
