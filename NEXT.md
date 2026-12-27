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

Done in 0.28.0: a realistic 3D preview of the finished pieces for every method on the Mold tab, made from the loaded model with the engine's own geometry: pull apart, a cutaway, one color for each material, and a picture for the folder and the build sheet.

Done in 0.29.0: the mother mold and its test slices leave room for the flap at each seam card on a planned skin, and gap webs and printer cuts go along when the model is turned or sized.

Done in 0.30.0: the preview shows seam cards with their flaps and the build's own room for them, and compares two methods side by side.

Done in 0.30.1: Suggest a spot prefers a side where the mother mold comes off past the flap, the ones along a cut included.

Done in 0.31.0: built-in estimated prices for the mold materials, filament, release agent and sealer.

Done in 0.31.1: the Mold advisor's figures checked against the makers' own documents, with the blanks filled where a maker publishes them: times between coats, to set and to cure, working time, mix ratio, mold life and release agents.

In order:

1. **Two-piece skins, checked at the bench.** Print a flange, brush both halves and pour a cast. Set the squeeze on the rubber edges, the key size and the gap to the model from results instead of judgment, and correct the order of work. Then: a parting line that steps or leans to follow the shape, more than one seam for skins that need three pieces, and the overhang on the Cuts tab counting the rubber edges too (now only the build says when a piece catches on them).
2. **Plaster piece molds.** The preview shows them as a plain block parted along the cuts, marked Approximate (`engine/pieces.py`). Turn the cuts into pieces with keys, wall thickness and printed dams to pour against, and check each piece against the pull it needs.
3. **Hand-laid mother molds.** The preview shows them as a contour shell with seam strips, marked Approximate, and draws plaster bandage and fiberglass 6 mm thick because no thickness is known. Parting lines and printed shims for plaster, troweled plastic and fiberglass shells.
4. **Better measurements.** Overhang that also counts parts hidden behind other parts after every cut, and thickness that ignores a relief's own backing.
5. **Fill in the prices and times.** The cost and time on every method are built (`engine/estimate.py`) and read `engine/mold_prices.json` and the `recoat` and `cure` facts. Until those are there they say Not available. Still unknown, because no maker publishes it: plaster bandage and fiberglass amounts, how long a plaster piece mold takes to dry, a fiberglass shell's cure, latex hardness and mold life, how much release agent and sealer a mold takes, and fiber for plaster shells. Check the filament estimate against a sliced plate.
6. **More from the results.** Photos with a result, and advice that counts the person's own product names. When a measurement is changed in the app, measure the scans behind old results again, so old and new numbers can be compared.
7. **Planned skins, checked against real ones.** Compare a brushed skin with the thickness that was planned, and set the 0.5 mm extra clearance from results instead of judgment. Record the planned thickness with a result. Thicker spots by hand (a filled undercut). Try a shell with room for a seam card's flap on a real skin. Suggest a spot could prefer a side where a cut already runs, so the pieces come off past the flap.
8. **Mold boxes, checked against a real pour.** Print and pour one of each kind, and set the joint room, printed wall and brace depth from results instead of judgment. Then: a stronger joint where a thin side is split for the printer, a bed that also fills in under overhangs on the first side, and a pour plug that can be placed by hand.
9. **Build sheets, checked at the bench.** Follow one for each kind of mold and correct the order of work, which is judgment for brushed skins, hand-laid mother molds and plaster pieces.
10. **Preview, next steps.** Skins in more than two pieces with edges and keys, once the flange can do them. A slit skin that bends open as a whole, instead of parting at its lips. A comparison picture on the build sheet. A picture on the build sheet without opening the preview first. The pieces a printer split makes, with their pegs.

In order:

1. **Two-piece skins, checked at the bench.** Print a flange, brush both halves and pour a cast. Set the squeeze on the rubber edges, the key size and the gap to the model from results instead of judgment, and correct the order of work. Then: a parting line that steps or leans to follow the shape, more than one seam for skins that need three pieces, and the overhang on the Cuts tab counting the rubber edges too (now only the build says when a piece catches on them).
2. **Plaster piece molds.** The preview shows them as a plain block parted along the cuts, marked Approximate (`engine/pieces.py`). Turn the cuts into pieces with keys, wall thickness and printed dams to pour against, and check each piece against the pull it needs.
3. **Hand-laid mother molds.** The preview shows them as a contour shell with seam strips, marked Approximate, and draws plaster bandage and fiberglass 6 mm thick because no thickness is known. Parting lines and printed shims for plaster, troweled plastic and fiberglass shells.
4. **Better measurements.** Overhang that also counts parts hidden behind other parts after every cut, and thickness that ignores a relief's own backing.
5. **Finish the prices and times.** Built-in prices (0.31.0, read 2026-12-27) are in `engine/mold_prices.json`; read them again from time to time. Times come from the `recoat` and `cure` facts. Not priced: fiberglass mother molds (no thickness, density or named product), and the glass fiber that goes into Hydrocal FGR 95, which the plaster total leaves out without saying so: price it or mark the total incomplete. Still unknown: plaster bandage and fiberglass amounts, how much release agent and sealer a mold takes, how long a plaster piece mold takes to dry, a fiberglass shell's cure, and latex hardness and mold life, because no maker publishes them. Pottery Plaster has one size only (50 lb). Check the filament estimate against a sliced plate.
6. **More from the results.** Photos with a result, and advice that counts the person's own product names. When a measurement is changed in the app, measure the scans behind old results again, so old and new numbers can be compared.
7. **Planned skins, checked against real ones.** Compare a brushed skin with the thickness that was planned, and set the 0.5 mm extra clearance from results instead of judgment. Record the planned thickness with a result. Thicker spots by hand (a filled undercut). Try a shell with room for a seam card's flap on a real skin.
8. **Mold boxes, checked against a real pour.** Print and pour one of each kind, and set the joint room, printed wall and brace depth from results instead of judgment. Then: a stronger joint where a thin side is split for the printer, a bed that also fills in under overhangs on the first side, and a pour plug that can be placed by hand.
9. **Build sheets, checked at the bench.** Follow one for each kind of mold and correct the order of work, which is judgment for brushed skins, hand-laid mother molds and plaster pieces.
10. **Preview, next steps.** Skins in more than two pieces with edges and keys, once the flange can do them. A slit skin that bends open as a whole, instead of parting at its lips. A comparison picture on the build sheet. A picture on the build sheet without opening the preview first. The pieces a printer split makes, with their pegs.
