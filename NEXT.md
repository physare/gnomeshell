# Next

Goal: GnomeShell is the number one tool for deciding how to make molds and mother molds, and in which material, by size, complexity and overhangs.

Done in 0.18.0: the Mold advisor measures the model and ranks complete methods.

Done in 0.19.0: results of real molds are recorded on the Mold tab, shown beside the advice for similar models, and used to suggest limit changes.

Done in 0.20.0: mother molds for a skin not made yet, designed from the original with a planned skin thickness.

Done in 0.21.0: printed mold boxes for poured rubber: open face, one block, and two halves with a printed bed, keys, a pour opening and vents.

Done in 0.22.0: a printable build sheet for every method, with the amounts, times, order of work and parts for the loaded model.

Done in 0.23.0: two-piece brushed skins: a printed flange along an upright cut, keys, and a mother mold with room for both rubber edges. The silicone insert comes off the concrete.

Done in 0.24.0: the model's size in inches beside mm, with a unit switch next to it.

Done in 0.25.0: an estimated cost and the time until the mold is ready on every method, with prices he can replace with his own.

Done in 0.26.0: the Mold advisor shows its findings on the model (closed gaps, suggested seams and cuts, thin parts, overhang), takes them on to the tools, and measures arms and legs one by one.

Done in 0.27.0: seam cards that lean along an arm or a leg, up to level, with a warning where the mother mold would catch on one. Cards stay in place when the model is turned or sized.

Done in 0.27.1: the Mold advisor's figures checked against the makers' own documents, with the blanks filled where a maker publishes them: times between coats, to set and to cure, working time, mix ratio, mold life and release agents.

In order:

1. **Two-piece skins, checked at the bench.** Print a flange, brush both halves and pour a cast. Set the squeeze on the rubber edges, the key size and the gap to the model from results instead of judgment, and correct the order of work. Then: a parting line that steps or leans to follow the shape, more than one seam for skins that need three pieces, and the overhang on the Cuts tab counting the rubber edges too (now only the build says when a piece catches on them).
2. **Plaster piece molds.** Turn the cuts into pieces with keys, wall thickness and printed dams to pour against, and check each piece against the pull it needs.
3. **Hand-laid mother molds.** Parting lines and printed shims for plaster, troweled plastic and fiberglass shells.
4. **Better measurements.** Overhang that also counts parts hidden behind other parts after every cut, and thickness that ignores a relief's own backing.
5. **Fill in the prices and times.** The cost and time on every method are built (`engine/estimate.py`) and read `engine/mold_prices.json` and the `recoat` and `cure` facts. Until those are there they say Not available. Still unknown, because no maker publishes it: plaster bandage and fiberglass amounts, how long a plaster piece mold takes to dry, a fiberglass shell's cure, latex hardness and mold life, how much release agent and sealer a mold takes, and fiber for plaster shells. Check the filament estimate against a sliced plate.
6. **More from the results.** Photos with a result, and advice that counts the person's own product names. When a measurement is changed in the app, measure the scans behind old results again, so old and new numbers can be compared.
7. **Planned skins, checked against real ones.** Compare a brushed skin with the thickness that was planned, and set the 0.5 mm extra clearance from results instead of judgment. Record the planned thickness with a result. Thicker spots by hand (a filled undercut), and the flap a seam card leaves.
8. **Mold boxes, checked against a real pour.** Print and pour one of each kind, and set the joint room, printed wall and brace depth from results instead of judgment. Then: a stronger joint where a thin side is split for the printer, a bed that also fills in under overhangs on the first side, and a pour plug that can be placed by hand.
9. **Build sheets, checked at the bench.** Follow one for each kind of mold and correct the order of work, which is judgment for brushed skins, hand-laid mother molds and plaster pieces.
