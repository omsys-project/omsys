// A cube of 1 m with a corner at the origin and edges along (1, 2, 2)/3, (2, 1, -2)/3 and
// (2, -2, 1)/3; the sizes come from mesh.size.
Point(1) = {0, 0, 0};
Point(2) = {1/3, 2/3, 2/3};
Line(1) = {1, 2};
side() = Extrude {2/3, 1/3, -2/3} { Curve{1}; };
block() = Extrude {2/3, -2/3, 1/3} { Surface{side(1)}; };
Physical Volume("block") = {block(1)};
e = 1e-3;
Physical Surface("third_plane") = {side(1)};
Physical Surface("third_end") = {block(0)};
Physical Surface("second_plane") = {block(2)};
Physical Surface("pulled") = {block(3)};
Physical Surface("second_end") = {block(4)};
Physical Surface("first_plane") = {block(5)};
