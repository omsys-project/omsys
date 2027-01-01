// Two slabs side by side, sharing the edge x = 1 m.
SetFactory("OpenCASCADE");
Rectangle(1) = {0, 0, 0, 1, 0.5};
Rectangle(2) = {1, 0, 0, 1, 0.5};
Coherence;
