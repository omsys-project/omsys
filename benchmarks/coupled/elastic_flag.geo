// The channel of Turek and Hron: 2.5 m x 0.41 m, a cylinder of radius 0.05 m at (0.2, 0.2), and
// behind it an elastic flag, 0.02 m thick, whose free end is at x = 0.6 m.
SetFactory("OpenCASCADE");
Rectangle(1) = {0, 0, 0, 2.5, 0.41};
Disk(2) = {0.2, 0.2, 0, 0.05};
Rectangle(3) = {0.2, 0.19, 0, 0.4, 0.02};
BooleanDifference(4) = { Surface{3}; Delete; }{ Surface{2}; };
BooleanDifference(5) = { Surface{1}; Delete; }{ Surface{2, 4}; };
Recursive Delete { Surface{2}; }
Point(100) = {0.6, 0.2, 0};  // where the deflection is published
BooleanFragments{ Surface{4, 5}; Delete; }{ Point{100}; Delete; }
e = 1e-4;
Physical Surface("flag") = Surface In BoundingBox{0.24, 0.19 - e, -e, 0.6 + e, 0.21 + e, e};
Physical Surface("channel") = Surface{:};
Physical Surface("channel") -= Surface In BoundingBox{0.24, 0.19 - e, -e, 0.6 + e, 0.21 + e, e};
Physical Curve("inlet") = Curve In BoundingBox{-e, -e, -e, e, 0.41 + e, e};
Physical Curve("outlet") = Curve In BoundingBox{2.5 - e, -e, -e, 2.5 + e, 0.41 + e, e};
Physical Curve("walls") = Curve In BoundingBox{-e, -e, -e, 2.5 + e, e, e};
Physical Curve("walls") += Curve In BoundingBox{-e, 0.41 - e, -e, 2.5 + e, 0.41 + e, e};
Physical Curve("walls") += Curve In BoundingBox{0.15 - e, 0.15 - e, -e, 0.249 + e, 0.25 + e, e};
Physical Curve("root") = Curve In BoundingBox{0.248, 0.19 - e, -e, 0.25 + e, 0.21 + e, e};
Physical Curve("walls") -= Curve In BoundingBox{0.248, 0.19 - e, -e, 0.25 + e, 0.21 + e, e};
Physical Curve("surface") = Curve In BoundingBox{0.248, 0.19 - e, -e, 0.6 + e, 0.21 + e, e};
Physical Curve("surface") -= Curve In BoundingBox{0.248, 0.19 - e, -e, 0.25 + e, 0.21 + e, e};
