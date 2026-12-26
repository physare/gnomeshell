# Next

Goal: GnomeShell is the number one tool for deciding how to make molds and mother molds, and in which material, by size, complexity and overhangs.

Done in 0.18.0: the Mold advisor measures the model and ranks complete methods.

Done in 0.19.0: results of real molds are recorded on the Mold tab, shown beside the advice for similar models, and used to suggest limit changes.

Done in 0.20.0: mother molds for a skin not made yet, designed from the original with a planned skin thickness.

Done in 0.21.0: printed mold boxes for poured rubber: open face, one block, and two halves with a printed bed, keys, a pour opening and vents.

Done in 0.22.0: a printable build sheet for every method, with the amounts, times, order of work and parts for the loaded model.

In order:

1. **Read the full data sheets.** The facts in `engine/mold_materials.json` were read from search excerpts of the makers' pages. Open each source, confirm the value, set `how` to `data sheet`, and fill the blanks: latex hardness, elongation, tear strength and castings per mold; plaster bandage and fiberglass thickness; wax and slip density.
2. **Geometry for two-piece skins.** A parting line around the model and a printed flange to brush both halves against, with keys, matched to the mother mold's cuts.
3. **Plaster piece molds.** Turn the cuts into pieces with keys, wall thickness and printed dams to pour against, and check each piece against the pull it needs.
4. **Hand-laid mother molds.** Parting lines and printed shims for plaster, troweled plastic and fiberglass shells.
5. **Better measurements.** Overhang that also counts parts hidden behind other parts after every cut, stretch limb by limb instead of from the summed outline, and thickness that ignores a relief's own backing.
6. **His own prices.** A price per kilogram or gallon he can type in, and the cost of each method from it. No prices until he does.
7. **More from the results.** Photos with a result, and advice that counts the person's own product names. When a measurement is changed in the app, measure the scans behind old results again, so old and new numbers can be compared.
8. **Planned skins, checked against real ones.** Compare a brushed skin with the thickness that was planned, and set the 0.5 mm extra clearance from results instead of judgment. Record the planned thickness with a result. Thicker spots by hand (a filled undercut), and the flap a seam card leaves.
9. **Mold boxes, checked against a real pour.** Print and pour one of each kind, and set the joint room, printed wall and brace depth from results instead of judgment. Then: a stronger joint where a thin side is split for the printer, a bed that also fills in under overhangs on the first side, and a pour plug that can be placed by hand.
10. **Build sheets, checked at the bench.** Follow one for each kind of mold and correct the order of work, which is judgment for brushed skins, hand-laid mother molds and plaster pieces. Fill in what still says Not published: time between coats, mix ratio, working time, how long a cast sets, and release agents for each original. Take the silicone insert's volume off the concrete.
