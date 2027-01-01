// A channel of height 1 m on a slab of 0.5 m, both 2 m long. They share the edge y = 0.
SetFactory("OpenCASCADE");
Rectangle(1) = {0, 0, 0, 2, 1};
Rectangle(2) = {0, -0.5, 0, 2, 0.5};
Coherence;
e = 1e-3;
Physical Surface("channel") = Surface In BoundingBox{-e, -e, -e, 2 + e, 1 + e, e};
Physical Surface("slab") = Surface In BoundingBox{-e, -0.5 - e, -e, 2 + e, e, e};
Physical Curve("inlet") = Curve In BoundingBox{-e, -e, -e, e, 1 + e, e};
Physical Curve("outlet") = Curve In BoundingBox{2 - e, -e, -e, 2 + e, 1 + e, e};
Physical Curve("middle") = Curve In BoundingBox{-e, 1 - e, -e, 2 + e, 1 + e, e};
Physical Curve("wall") = Curve In BoundingBox{-e, -e, -e, 2 + e, e, e};
Physical Curve("slab_left") = Curve In BoundingBox{-e, -0.5 - e, -e, e, e, e};
Physical Curve("slab_right") = Curve In BoundingBox{2 - e, -0.5 - e, -e, 2 + e, e, e};
Physical Curve("slab_bottom") = Curve In BoundingBox{-e, -0.5 - e, -e, 2 + e, -0.5 + e, e};
