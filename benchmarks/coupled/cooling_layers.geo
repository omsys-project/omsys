// Two layers, each 1 m long and 0.5 m high. They share the edge y = 0.5 m.
SetFactory("OpenCASCADE");
Rectangle(1) = {0, 0, 0, 1, 0.5};
Rectangle(2) = {0, 0.5, 0, 1, 0.5};
Coherence;
e = 1e-3;
Physical Surface("lower") = Surface In BoundingBox{-e, -e, -e, 1 + e, 0.5 + e, e};
Physical Surface("upper") = Surface In BoundingBox{-e, 0.5 - e, -e, 1 + e, 1 + e, e};
Physical Curve("bottom") = Curve In BoundingBox{-e, -e, -e, 1 + e, e, e};
Physical Curve("shared") = Curve In BoundingBox{-e, 0.5 - e, -e, 1 + e, 0.5 + e, e};
Physical Curve("top") = Curve In BoundingBox{-e, 1 - e, -e, 1 + e, 1 + e, e};
Physical Curve("left") = Curve In BoundingBox{-e, 0.5 - e, -e, e, 1 + e, e};
Physical Curve("right") = Curve In BoundingBox{1 - e, 0.5 - e, -e, 1 + e, 1 + e, e};
