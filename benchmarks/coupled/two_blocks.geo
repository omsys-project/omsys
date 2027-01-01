// Two blocks side by side, sharing the face x = 1 m.
SetFactory("OpenCASCADE");
Box(1) = {0, 0, 0, 1, 0.5, 0.5};
Box(2) = {1, 0, 0, 1, 0.5, 0.5};
Coherence;
