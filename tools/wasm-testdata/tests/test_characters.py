"""Tests of the character generator (ttd/characters.py): the rig the wizard
and the skeleton share, their animation, their meshes and their swords."""
import math
import os
import tempfile
import unittest

from ttd import characters
from ttd import ghoul2 as g

from .g2reader import Gla, Glm

CODE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "code")
ANIMS_H = os.path.join(CODE, "game", "anims.h")


def joints(rig, frame):
    """Where every bone's joint is in a stored frame, composed as the engine
    composes it: final[bone] = final[parent] * frame[bone]."""
    final = []
    for bone, matrix in zip(rig.bones, rig.frames[frame]):
        final.append(g.xf_mul(final[bone.parent], matrix) if bone.parent >= 0 else matrix)
    return ({bone.name: g.xf_point(final[i], bone.position) for i, bone in enumerate(rig.bones)},
            {bone.name: final[i][0] for i, bone in enumerate(rig.bones)})


def distance(a, b):
    return g.length(g.sub(a, b))


class Rig(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rig = characters.build_rig()

    def test_has_what_the_game_looks_up_on_a_humanoid(self):
        with open(os.path.join(CODE, "game", "g_client.cpp"), encoding="latin-1") as f:
            game = f.read()
        names = ["model_root", "pelvis", "Motion", "lower_lumbar", "upper_lumbar", "thoracic", "cervical", "cranium",
                 "*head_eyes", "*r_hand", "*l_hand", "*r_arm_elbow", "*l_arm_elbow", "*hips_r_knee", "*hips_l_knee",
                 "*r_leg_foot", "*l_leg_foot"]
        for name in names:
            self.assertIn('"%s"' % name, game, "the game does not ask for " + name)
            self.assertIn(name, self.rig.by_name)

    def test_bolts_are_always_transformed(self):
        for bone in self.rig.bones:
            self.assertEqual(bone.flags, 1 if bone.name.startswith("*") else 0, bone.name)

    def test_is_found_as_a_humanoid(self):
        # the game turns its sword combat on for skeletons under _humanoid*
        self.assertTrue(characters.RIG_DIR.startswith("models/players/_humanoid"))
        self.assertEqual(characters.RIG_NAME, characters.RIG_DIR + "/" + characters.RIG_DIR.split("/")[-1])
        # and also looks for "<rig>_<map name>", in a 64 character buffer
        self.assertLess(len(characters.RIG_NAME + "_wasm_test.gla"), 64)

    def test_left_is_right_mirrored(self):
        for bone in self.rig.bones:
            name = bone.name
            other = None
            if name[0] == "r" and "l" + name[1:] in self.rig.by_name:
                other = "l" + name[1:]
            elif "_r_" in name or name.startswith("*r_"):
                other = name.replace("_r_", "_l_").replace("*r_", "*l_")
            if other:
                x, y, z = bone.position
                self.assertEqual(self.rig.position(other), (x, -y, z), name)
                self.assertLess(y, 0.0, name)                # right is -Y: +X is forward, +Z up

    def test_bolt_axes(self):
        rig = self.rig
        eyes = rig.bones[rig.index("*head_eyes")]
        self.assertEqual(g.mat_vec(eyes.axes, (0, -1, 0)), (1, 0, 0))      # looks forward along its -Y
        self.assertEqual(g.mat_vec(eyes.axes, (0, 0, 1)), (0, 0, 1))
        for side in "rl":
            foot = rig.bones[rig.index("*%s_leg_foot" % side)]
            self.assertEqual(g.mat_vec(foot.axes, (0, -1, 0)), (0, 0, -1))  # -Y points at the ground
            self.assertEqual(foot.position[2], characters.FLOOR_Z)
        # the soles are 24 below the origin, as the player's bounding box has them
        self.assertEqual(characters.FLOOR_Z, -24.0)

    def test_is_written_facing_the_way_the_engine_draws(self):
        rig = characters.build_rig()
        rig.add_frame(g.Pose())
        gla = Gla(rig.write())
        self.assertEqual(gla.name, characters.RIG_NAME)
        eyes = gla.bones[gla.bone_index("*head_eyes")]["base"]
        # forward (+X here) is -Y in the file
        self.assertEqual([round(row[3], 4) for row in eyes], [0.0, -3.4, 37.0])
        right_hand = gla.bones[gla.bone_index("*r_hand")]["base"]
        self.assertLess(right_hand[0][3], 0.0)               # the right hand is at -X in the file


class Animation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rig = characters.build_rig()
        cls.clips = characters.Clips(cls.rig)
        cls.clips.build_basic()

    def frames(self, name):
        first, count, _loop, _fps = self.clips.table[name]
        return range(first, first + count)

    def test_clips(self):
        table = self.clips.table
        self.assertEqual(set(table), {"stand", "walk", "walkback", "run", "runback", "crouch", "crouchdown",
                                      "crouchup", "jump", "inair", "land", "roll", "pain", "death", "dead", "getup"})
        at = 0
        for first, count, loop, fps in sorted(table.values()):
            self.assertEqual(first, at)                      # one after the other, no frame unused
            self.assertGreaterEqual(count, 2)
            self.assertIn(loop, (0, -1))
            self.assertTrue(5 <= fps <= 30)
            at += count
        self.assertEqual(at, len(self.rig.frames))
        looping = {name for name, entry in table.items() if entry[2] == 0}
        self.assertEqual(looping, {"stand", "walk", "walkback", "run", "runback", "crouch", "inair", "dead"})

    def test_bones_do_not_stretch(self):
        rest = {bone.name: bone.position for bone in self.rig.bones}
        for frame in range(len(self.rig.frames)):
            at, _rotations = joints(self.rig, frame)
            for bone in self.rig.bones:
                if bone.parent < 0 or bone.name == "pelvis":    # the hips are moved about as a whole
                    continue
                parent = self.rig.bones[bone.parent].name
                self.assertAlmostEqual(distance(at[bone.name], at[parent]), distance(rest[bone.name], rest[parent]),
                                       places=6, msg="%s in frame %d" % (bone.name, frame))

    def test_a_foot_is_on_the_floor_when_standing_walking_and_running(self):
        for name in ("stand", "walk", "walkback", "run", "runback"):
            for frame in self.frames(name):
                at, _rotations = joints(self.rig, frame)
                lowest = min(at["rtalus"][2], at["ltalus"][2])
                self.assertAlmostEqual(lowest, characters.ANKLE_Z, places=6, msg="%s frame %d" % (name, frame))

    def test_standing_holds_the_sword_ready(self):
        first = self.frames("stand")[0]
        at, rotations = joints(self.rig, first)
        self.assertLess(distance(at["rhand"], characters.READY_HAND), 0.01)
        blade = g.mat_vec(rotations["rhand"], (0, 0, 1))      # a held sword stands along the hand's +Z
        self.assertGreater(g.dot(blade, characters.READY_BLADE), 0.999)
        # breathing: the hand rises and falls a little, and the loop closes
        heights = [joints(self.rig, f)[0]["rhand"][2] for f in self.frames("stand")]
        self.assertAlmostEqual(max(heights) - min(heights), 0.7, places=2)
        self.assertLess(abs(heights[0] - heights[-1]), 0.2)

    def test_walking_swings_the_legs_in_turn(self):
        walk = [joints(self.rig, f)[0] for f in self.frames("walk")]
        right = [at["rtibia"][0] - at["pelvis"][0] for at in walk]     # how far forward the knee is
        left = [at["ltibia"][0] - at["pelvis"][0] for at in walk]
        self.assertGreater(max(right), 4.0)
        self.assertLess(min(right), -4.0)
        for r, l in zip(right, left):
            self.assertAlmostEqual(r, -l, places=5)           # one forward as the other goes back
        # running strides further than walking
        run = [joints(self.rig, f)[0] for f in self.frames("run")]
        self.assertGreater(max(at["rtibia"][0] - at["pelvis"][0] for at in run), max(right) + 2.0)

    def test_backwards_is_forwards_reversed(self):
        for forward, backward in (("walk", "walkback"), ("run", "runback")):
            a = [self.rig.frames[f] for f in self.frames(forward)]
            b = [self.rig.frames[f] for f in self.frames(backward)]
            self.assertEqual(a, b[::-1])

    def test_crouching_and_getting_up(self):
        stand = joints(self.rig, self.frames("stand")[0])[0]["pelvis"][2]
        crouch = joints(self.rig, self.frames("crouch")[0])[0]["pelvis"][2]
        self.assertLess(crouch, stand - 8.0)
        down = [joints(self.rig, f)[0]["pelvis"][2] for f in self.frames("crouchdown")]
        up = [joints(self.rig, f)[0]["pelvis"][2] for f in self.frames("crouchup")]
        self.assertEqual(down, sorted(down, reverse=True))
        self.assertEqual(up, sorted(up))
        self.assertAlmostEqual(down[-1], crouch)
        # feet stay under the body: ankles near the floor
        at = joints(self.rig, self.frames("crouch")[0])[0]
        self.assertAlmostEqual(at["rtalus"][2], characters.ANKLE_Z, delta=0.5)

    def test_dying_ends_flat_on_the_back(self):
        frames = self.frames("death")
        start = joints(self.rig, frames[0])[0]
        end = joints(self.rig, frames[-1])[0]
        self.assertGreater(start["cranium"][2], 30.0)
        self.assertLess(end["cranium"][2], characters.FLOOR_Z + 6.0)
        self.assertLess(end["cranium"][0], -30.0)             # fell backwards
        self.assertLess(abs(end["pelvis"][2] - end["thoracic"][2]), 1.0)
        # nothing goes through the floor on the way
        for frame in frames:
            at = joints(self.rig, frame)[0]
            self.assertGreater(min(p[2] for p in at.values()), characters.FLOOR_Z - 0.5, frame)
        self.assertEqual(self.rig.frames[self.frames("dead")[0]], self.rig.frames[frames[-1]])
        self.assertEqual([self.rig.frames[f] for f in self.frames("getup")], [self.rig.frames[f] for f in frames][::-1])

    def test_pain_flinches_and_recovers(self):
        frames = self.frames("pain")
        self.assertEqual(self.rig.frames[frames[0]], self.rig.frames[frames[-1]])
        before = joints(self.rig, frames[0])[0]
        worst = joints(self.rig, frames[2])[0]
        self.assertLess(worst["cranium"][0], before["cranium"][0] - 3.0)     # thrown back
        self.assertGreater(worst["lhand"][2], before["lhand"][2] + 3.0)       # the free hand comes up


class SwordWork(unittest.TestCase):
    def setUp(self):
        self.rig = characters.build_rig()
        self.clips = characters.Clips(self.rig)

    def test_positions(self):
        self.assertEqual(set(characters.SWORD_POSITIONS), {"T_", "TR", "_R", "BR", "B_", "BL", "_L", "TL"})
        hand, blade, twist = self.clips.sword_point("TR")
        self.assertLess(hand[1], characters.READY_HAND[1])    # further right
        self.assertGreater(hand[2], characters.READY_HAND[2])  # and higher
        self.assertLess(blade[1], 0.0)
        self.assertGreater(blade[2], 0.0)
        self.assertLess(twist, 0.0)
        self.assertEqual(self.clips.sword_point("S1"), (characters.READY_HAND, characters.READY_BLADE, 0.0))
        # top and bottom mirror each other, as do left and right
        self.assertAlmostEqual(characters._sword_hand("TL")[1] + characters._sword_hand("TR")[1], -8.0)
        self.assertAlmostEqual(characters._sword_hand("T_")[2] + characters._sword_hand("B_")[2], 50.0)

    def test_swing_goes_from_one_position_to_the_other(self):
        self.clips.sword_move("swing", "TR", "BL", 9, True)
        first, count, loop, fps = self.clips.table["swing"]
        self.assertEqual((count, loop, fps), (9, -1, 20))
        start, start_rotations = joints(self.rig, first)
        end, end_rotations = joints(self.rig, first + count - 1)
        self.assertLess(distance(start["rhand"], characters._sword_hand("TR")), 0.05)
        self.assertLess(distance(end["rhand"], characters._sword_hand("BL")), 0.05)
        self.assertGreater(g.dot(g.mat_vec(start_rotations["rhand"], (0, 0, 1)), characters._sword_blade("TR")), 0.999)
        self.assertGreater(g.dot(g.mat_vec(end_rotations["rhand"], (0, 0, 1)), characters._sword_blade("BL")), 0.999)
        # on the way the blade comes round the front, pointing ahead
        middle, middle_rotations = joints(self.rig, first + 4)
        self.assertGreater(g.mat_vec(middle_rotations["rhand"], (0, 0, 1))[0], 0.8)
        self.assertGreater(middle["rhand"][0], start["rhand"][0] + 2.0)
        # and the body goes into it: lowest in the middle
        self.assertLess(middle["pelvis"][2], start["pelvis"][2] - 0.3)

    def test_transition_goes_straight(self):
        self.clips.sword_move("move", "S1", "T_", 4, False)
        first, count, _loop, _fps = self.clips.table["move"]
        self.assertEqual(count, 4)
        start, end = joints(self.rig, first)[0], joints(self.rig, first + 3)[0]
        self.assertLess(distance(start["rhand"], characters.READY_HAND), 0.05)
        self.assertLess(distance(end["rhand"], characters._sword_hand("T_")), 0.05)
        self.assertAlmostEqual(start["pelvis"][2], end["pelvis"][2])

    def test_a_move_is_built_once(self):
        self.clips.sword_move("move", "TR", "BL", 5, False)
        self.clips.parry("parry", "T_")
        frames = len(self.rig.frames)
        entry = dict(self.clips.table)
        self.clips.sword_move("move", "TL", "BR", 9, True)
        self.clips.parry("parry", "B_")
        self.assertEqual(len(self.rig.frames), frames)
        self.assertEqual(self.clips.table, entry)

    def test_parries_put_the_blade_in_the_way(self):
        expected = {
            "T_": lambda b: abs(b[1]) > 0.9 and b[2] > 0.0,          # level across, above the head
            "B_": lambda b: abs(b[1]) > 0.9 and b[2] < 0.0,
            "_R": lambda b: b[2] > 0.95,                             # upright at the side
            "_L": lambda b: b[2] > 0.95,
            "TR": lambda b: b[1] > 0.5 and b[2] > 0.5,               # tip up and in towards the middle
            "BL": lambda b: b[1] < -0.5 and b[2] < -0.5,
        }
        for position, in_the_way in expected.items():
            self.clips.parry("parry_" + position, position)
            first, count, loop, _fps = self.clips.table["parry_" + position]
            self.assertEqual((count, loop), (5, -1))
            at, rotations = joints(self.rig, first + count - 1)
            blade = g.mat_vec(rotations["rhand"], (0, 0, 1))
            self.assertTrue(in_the_way(blade), "%s: blade %r" % (position, blade))
            left, up = characters.SWORD_POSITIONS[position]
            # the hand goes to the side that is being guarded
            self.assertAlmostEqual(at["rhand"][1], -3.0 + 5.5 * left, delta=0.3)
            self.assertAlmostEqual(at["rhand"][2], 24.0 + 5.0 * up, delta=0.3)
            # and starts from the ready stance
            self.assertLess(distance(joints(self.rig, first)[0]["rhand"], characters.READY_HAND), 0.05)

    def test_an_arm_reaches_as_far_as_it_can(self):
        """A target out of reach leaves the arm straight towards it."""
        pose = g.Pose()
        target = (40.0, -7.0, 28.0)
        characters._arm(self.rig, pose, "r", target)
        self.rig.add_frame(pose)
        at, _rotations = joints(self.rig, len(self.rig.frames) - 1)
        shoulder = self.rig.position("rhumerus")
        reach = distance(at["rhand"], shoulder)
        self.assertAlmostEqual(reach, characters.UPPER_ARM + characters.FOREARM, delta=0.06)
        self.assertGreater(g.dot(g.normalize(g.sub(at["rhand"], shoulder)), (1, 0, 0)), 0.999)


class AnimationConfig(unittest.TestCase):
    def setUp(self):
        self.rig = characters.build_rig()
        self.clips = characters.Clips(self.rig)
        self.clips.build_basic()

    def lines(self, names):
        text = characters.animation_cfg(self.clips, names)
        rows = text.splitlines()
        self.assertTrue(rows[0].startswith("//"))
        parsed = {}
        for row in rows[1:]:
            name, first, count, loop, fps = row.split("\t")
            self.assertNotIn(name, parsed)
            parsed[name] = (int(first), int(count), int(loop), int(fps))
        self.assertEqual(list(parsed), list(names))
        return parsed

    def test_sword_animations_get_moves_of_their_own(self):
        cfg = self.lines(["BOTH_A1_T__B_", "BOTH_A3_T__B_", "BOTH_T1_T__BR", "BOTH_S1_S1_T_", "BOTH_R1_T__S1",
                          "BOTH_B1_BR___", "BOTH_D1_TL___", "BOTH_V1_BR_S1", "BOTH_P1_S1_T_", "BOTH_K1_S1_TR",
                          "BOTH_H1_S1_BL", "BOTH_P1_S1_XX"])
        table = self.clips.table
        self.assertEqual(cfg["BOTH_A1_T__B_"], table["swing_T__B_"])
        self.assertEqual(table["swing_T__B_"][1:], (9, -1, 20))
        self.assertEqual(cfg["BOTH_A3_T__B_"], cfg["BOTH_A1_T__B_"])        # every style shares the move
        self.assertEqual(cfg["BOTH_T1_T__BR"], table["move_T__BR"])
        self.assertEqual(table["move_T__BR"][1], 5)
        self.assertEqual(cfg["BOTH_S1_S1_T_"], table["move_S1_T_"])
        self.assertEqual(table["move_S1_T_"][1], 4)
        self.assertEqual(cfg["BOTH_R1_T__S1"], table["move_T__S1"])
        self.assertEqual(cfg["BOTH_B1_BR___"], table["move_BR_S1"])         # a bounce goes back to ready
        self.assertEqual(cfg["BOTH_D1_TL___"], table["move_TL_S1"])
        self.assertEqual(cfg["BOTH_V1_BR_S1"], table["move_BR_S1"])
        self.assertEqual(cfg["BOTH_P1_S1_T_"], table["parry_T_"])
        self.assertEqual(cfg["BOTH_K1_S1_TR"], table["parry_TR"])
        self.assertEqual(cfg["BOTH_H1_S1_BL"], table["parry_BL"])
        self.assertEqual(cfg["BOTH_P1_S1_XX"], table["stand"])              # not a position: nothing to guard

    def test_other_animations_go_to_the_nearest_clip(self):
        expected = {
            "BOTH_DEATH1": "death", "BOTH_DEAD1": "dead", "BOTH_DEADFLOP1": "dead", "BOTH_DISMEMBER_HEAD1": "death",
            "BOTH_GETUP1": "getup", "BOTH_KNOCKDOWN1": "death", "BOTH_PAIN1": "pain", "BOTH_CHOKE1": "pain",
            "BOTH_ROLL_F": "roll", "BOTH_INAIR1": "inair", "BOTH_LAND1": "land", "BOTH_JUMP1": "jump",
            "BOTH_FLIP_F": "jump", "BOTH_UNCROUCH1": "crouchup", "BOTH_SIT1": "crouch",
            # down into a crouch, staying in it and moving about in it
            "BOTH_CROUCH1": "crouchdown", "BOTH_CROUCH4": "crouchdown", "BOTH_CROUCH1IDLE": "crouch",
            "BOTH_CROUCH1WALK": "crouch", "BOTH_TURNCROUCH1": "crouch",
            "BOTH_RUNBACK1": "runback", "BOTH_WALKBACK1": "walkback", "BOTH_RUN1": "run", "BOTH_WALK1": "walk",
            "LEGS_WALKBACK1": "walkback", "LEGS_RUN1": "run",
            # nothing fits: the ready stance
            "BOTH_STAND1": "stand", "LEGS_TURN1": "stand", "FACE_TALK1": "stand",
            # only the whole body and the legs are looked at
            "TORSO_RUN_AWAY": "stand",
        }
        cfg = self.lines(list(expected))
        for name, clip in expected.items():
            self.assertEqual(cfg[name], self.clips.table[clip], name)

    def test_attacks_without_a_sword_position_swing_all_the_same(self):
        cfg = self.lines(["BOTH_ATTACK1", "BOTH_MELEE1", "BOTH_LUNGE2_B__T_", "BOTH_KICK_F", "TORSO_ATTACK1"])
        swing = self.clips.table["swing_TR_BL"]
        for name in ("BOTH_ATTACK1", "BOTH_MELEE1", "BOTH_LUNGE2_B__T_", "BOTH_KICK_F"):
            self.assertEqual(cfg[name], swing)
        self.assertEqual(cfg["TORSO_ATTACK1"], self.clips.table["stand"])

    def test_every_animation_of_the_game_has_frames(self):
        names = characters.read_anim_names(ANIMS_H)
        cfg = self.lines(names)
        total = len(self.rig.frames)
        for name, (first, count, loop, fps) in cfg.items():
            self.assertTrue(0 <= first and count >= 2 and first + count <= total, name)
            self.assertIn(loop, (0, -1), name)
            self.assertGreater(fps, 0, name)
        # sword fighting found its moves: attacks do not fall back to standing
        stand = self.clips.table["stand"]
        attacks = [name for name in names if name.startswith("BOTH_A") and name[6:8].isdigit() is False
                   and len(name) == 13 and name[5] == "A"]
        self.assertGreater(len(attacks), 40)
        for name in attacks:
            self.assertNotEqual(cfg[name], stand, name)
        # every clip that was made is used by something
        self.assertEqual({entry for entry in cfg.values()}, set(self.clips.table.values()))
        # the game reads the file into a buffer of 80000 characters
        self.assertLess(len(characters.animation_cfg(self.clips, names)), 80000)

    def test_too_long_for_the_game_is_refused(self):
        with self.assertRaisesRegex(AssertionError, "too long for the game's parser"):
            characters.animation_cfg(self.clips, ["BOTH_STAND%d" % i for i in range(5000)])


class AnimationNames(unittest.TestCase):
    def test_the_games_list(self):
        names = characters.read_anim_names(ANIMS_H)
        self.assertEqual(names[:3], ["FACE_TALK0", "FACE_TALK1", "FACE_TALK2"])
        self.assertEqual(len(names), len(set(names)))
        self.assertNotIn("MAX_ANIMATIONS", names)
        for name in ("BOTH_A1_T__B_", "BOTH_STAND1", "BOTH_DEATH1", "LEGS_TURN180"):
            self.assertIn(name, names)
        self.assertGreater(len(names), 1500)

    def test_enum_order_comments_and_the_end(self):
        lines = ["// typedef enum is not here yet\n", "IGNORED_BEFORE,\n", "typedef enum //# animNumber_e\n", "{\n"]
        lines += ["\tBOTH_ANIM%d,\t\t//# comment, with a comma\n" % i for i in range(1001)]
        lines += ["\t//BOTH_COMMENTED_OUT,\n", "\tLAST_ONE,\n", "\tMAX_ANIMATIONS,\n", "\tAFTER_THE_END,\n", "} animNumber_t;\n"]
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "anims.h")
            with open(path, "w", encoding="latin-1") as f:
                f.writelines(lines)
            names = characters.read_anim_names(path)
        self.assertEqual(names, ["BOTH_ANIM%d" % i for i in range(1001)] + ["LAST_ONE"])

    def test_a_file_that_is_not_the_list_is_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "anims.h")
            with open(path, "w", encoding="latin-1") as f:
                f.write("typedef enum\n{\n\tONE,\n\tTWO,\n\tMAX_ANIMATIONS\n};\n")
            with self.assertRaisesRegex(AssertionError, "could not read animation names"):
                characters.read_anim_names(path)


def bounds(surfaces):
    points = [v["position"] for surface in surfaces for v in surface["verts"]]
    return tuple(min(p[i] for p in points) for i in range(3)), tuple(max(p[i] for p in points) for i in range(3))


class Models(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rig = characters.build_rig()
        cls.meshes = {"wizard": characters.build_wizard(cls.rig), "skeleton": characters.build_skeleton(cls.rig)}
        cls.files = {name: Glm(mesh.write()) for name, mesh in cls.meshes.items()}

    def test_files_are_sound(self):
        directories = {"wizard": characters.WIZARD_DIR, "skeleton": characters.SKELETON_DIR}
        for name, glm in self.files.items():
            mesh = self.meshes[name]
            self.assertEqual(glm.name, directories[name] + "/model.glm")
            self.assertEqual(glm.anim_name, characters.RIG_NAME)
            self.assertEqual(glm.num_bones, len(self.rig.bones))
            self.assertEqual(glm.num_surfaces, len(mesh.surfaces))
            names = [h["name"] for h in glm.hierarchy]
            self.assertEqual(len(names), len(set(names)))
            for surface_name in names:
                # the engine lower-cases surface names and switches off those ending in "_off"
                self.assertEqual(surface_name, surface_name.lower())
                self.assertFalse(surface_name.endswith("_off"))
            self.assertEqual(mesh.skin(), "".join("%s,%s\n" % (h["name"], h["shader"]) for h in glm.hierarchy))
            for h in glm.hierarchy:
                self.assertTrue(h["shader"].startswith(directories[name] + "/"), h["shader"])
            for surface in glm.lods[0]:
                self.assertTrue(0 < len(surface["verts"]) <= 1000)
                self.assertTrue(0 < len(surface["refs"]) <= 32)
                self.assertTrue(all(0 <= ref < len(self.rig.bones) for ref in surface["refs"]))
                self.assertEqual(len(surface["refs"]), len(set(surface["refs"])))
                for tri in surface["tris"]:
                    self.assertTrue(all(0 <= i < len(surface["verts"]) for i in tri))
                    self.assertEqual(len(set(tri)), 3)
                for vert in surface["verts"]:
                    self.assertAlmostEqual(g.length(vert["normal"]), 1.0, places=4)
                    self.assertTrue(all(ref < len(surface["refs"]) for ref, _w in vert["weights"]))
                    self.assertTrue(all(weight > 0.0 for _ref, weight in vert["weights"]), vert["weights"])

    def test_stand_on_the_floor_and_face_forward(self):
        for name, glm in self.files.items():
            low, high = bounds(glm.lods[0])
            # soles on the floor (the wizard's curled toes dip a sixth of a unit into it)
            self.assertAlmostEqual(low[2], characters.FLOOR_Z, delta=0.2, msg=name)
            self.assertGreater(high[2], 36.0, name)
            # the same width to the left and to the right, which is X in the file
            # (not to the last decimal: the sleeves have an odd number of sides)
            self.assertAlmostEqual(low[0], -high[0], delta=0.5, msg=name)
            head = [s for s, h in zip(glm.lods[0], glm.hierarchy) if h["name"] == "head"]
            head_low, head_high = bounds(head)
            # the face is at -Y, where the engine has a character's front
            self.assertLess(head_low[1], -4.0, name)
            self.assertGreater(-head_low[1], head_high[1] + 0.5, name)

    def test_wizard_wears_a_robe_a_beard_and_a_pointed_hat(self):
        glm = self.files["wizard"]
        shaders = {h["name"]: h["shader"].split("/")[-1] for h in glm.hierarchy}
        self.assertEqual({n: s for n, s in shaders.items() if s == "robe"},
                         {"hips": "robe", "torso": "robe", "r_arm": "robe", "l_arm": "robe"})
        self.assertEqual(shaders["head_hat"], "hat")
        self.assertEqual(shaders["head_beard"], "beard")
        by_name = {h["name"]: s for s, h in zip(glm.lods[0], glm.hierarchy)}
        _low, top = bounds(glm.lods[0])
        hat_low, hat_high = bounds([by_name["head_hat"]])
        self.assertEqual(hat_high[2], top[2])                    # nothing is higher than the hat's point
        self.assertGreater(hat_high[2] - hat_low[2], 15.0)
        self.assertGreater(hat_high[0] - hat_low[0], 16.0)       # a wide brim
        # the robe reaches nearly to the floor, the beard down the chest
        self.assertLess(bounds([by_name["hips"]])[0][2], characters.FLOOR_Z + 2.0)
        beard_low, beard_high = bounds([by_name["head_beard"]])
        self.assertLess(beard_low[2], 26.0)
        self.assertGreater(beard_high[2], 33.0)

    def test_wizard_robe_bends_with_the_body(self):
        self.assertEqual(characters._spine_weights((0, 0, 5.0)), "pelvis")
        self.assertEqual(characters._spine_weights((0, 0, 9.5)), (("pelvis", 0.5), ("lower_lumbar", 0.5)))
        self.assertEqual(characters._spine_weights((0, 0, 17.0)), (("lower_lumbar", 0.0), ("upper_lumbar", 1.0)))
        self.assertEqual(characters._spine_weights((0, 0, 30.0)), "thoracic")

        top = dict(characters._skirt_weights((0.0, 0.0, characters.HIP_Z + 3.0)))
        self.assertEqual(top, {"pelvis": 1.0, "rfemurYZ": 0.0, "lfemurYZ": 0.0})
        hem = dict(characters._skirt_weights((0.0, 0.0, characters.FLOOR_Z)))
        self.assertAlmostEqual(hem["rfemurYZ"], 0.3)
        self.assertAlmostEqual(hem["lfemurYZ"], 0.3)
        self.assertAlmostEqual(sum(hem.values()), 1.0)
        right = dict(characters._skirt_weights((0.0, -7.0, characters.FLOOR_Z)))
        self.assertAlmostEqual(right["rfemurYZ"], 0.6)
        self.assertEqual(right["lfemurYZ"], 0.0)

        sleeve = characters._sleeve_weights("r")
        self.assertEqual(sleeve((-1.0, 0, 0)), (("thoracic", 0.5), ("rhumerus", 0.5)))
        self.assertEqual(sleeve((5.0, 0, 0)), "rhumerus")
        self.assertEqual(sleeve((characters.UPPER_ARM, 0, 0)), (("rhumerus", 0.5), ("rradius", 0.5)))
        self.assertEqual(sleeve((15.0, 0, 0)), "rradius")
        self.assertEqual(characters._sleeve_weights("l")((15.0, 0, 0)), "lradius")

        # in the model: the skirt's hem follows the legs, its top does not
        glm = self.files["wizard"]
        hips = glm.lods[0][[h["name"] for h in glm.hierarchy].index("hips")]
        legs = {self.rig.index("rfemurYZ"), self.rig.index("lfemurYZ")}
        top, hem = [], []
        for vert in hips["verts"]:
            on_legs = sum(w for ref, w in vert["weights"] if hips["refs"][ref] in legs)
            if vert["position"][2] < -10.0:
                hem.append(on_legs)
            elif vert["position"][2] > characters.HIP_Z + 1.9:
                top.append(on_legs)
        self.assertGreater(len(hem), 10)
        self.assertGreater(len(top), 10)
        self.assertGreater(min(hem), 0.25)
        self.assertLess(max(top), 0.01)

    def test_skeleton_is_made_of_stiff_bones(self):
        glm = self.files["skeleton"]
        names = [h["name"] for h in glm.hierarchy]
        self.assertEqual(sorted(names), sorted(["hips", "torso", "torso_ribs_r", "torso_ribs_l", "r_arm", "r_hand",
                                                "l_arm", "l_hand", "head", "head_eyes", "r_leg", "l_leg"]))
        shaders = {h["name"]: h["shader"].split("/")[-1] for h in glm.hierarchy}
        self.assertEqual({s for n, s in shaders.items() if n != "head_eyes"}, {"bone"})
        self.assertEqual(shaders["head_eyes"], "dark")
        for surface in glm.lods[0]:
            for vert in surface["verts"]:
                self.assertEqual(len(vert["weights"]), 1)        # no piece bends
        by_name = dict(zip(names, glm.lods[0]))
        for part in ("arm", "hand", "leg"):
            right, left = bounds([by_name["r_" + part]]), bounds([by_name["l_" + part]])
            self.assertEqual(len(by_name["r_" + part]["verts"]), len(by_name["l_" + part]["verts"]))
            for axis in (1, 2):
                self.assertAlmostEqual(right[0][axis], left[0][axis], places=4)
            self.assertAlmostEqual(right[0][0], -left[1][0], places=4)   # mirrored across the middle
        self.assertEqual(characters._spine_bone(9.0), "pelvis")
        self.assertEqual(characters._spine_bone(12.0), "lower_lumbar")
        self.assertEqual(characters._spine_bone(20.0), "upper_lumbar")
        self.assertEqual(characters._spine_bone(25.0), "thoracic")

    def test_long_bones_have_their_knobs(self):
        both = g.Surface("s", "shader")
        characters._long_bone(both, "rhumerus", (0, 0, 0), (10, 0, 0), 0.5, 1.0, 1.0)
        one = g.Surface("s", "shader")
        characters._long_bone(one, "rhumerus", (0, 0, 0), (10, 0, 0), 0.5, 0.0, 1.0)
        bare = g.Surface("s", "shader")
        characters._long_bone(bare, "rhumerus", (0, 0, 0), (10, 0, 0), 0.5, 0.0, 0.0)
        self.assertGreater(len(both.verts), len(one.verts))
        self.assertGreater(len(one.verts), len(bare.verts))
        # knobs of radius 1 past both ends (a little less: they are made of flat faces)
        self.assertAlmostEqual(min(v[0][0] for v in both.verts), -1.0, delta=0.15)
        self.assertAlmostEqual(max(v[0][0] for v in both.verts), 11.0, delta=0.15)
        self.assertAlmostEqual(min(v[0][0] for v in one.verts), 0.0)
        self.assertEqual({v[3] for v in both.verts}, {(("rhumerus", 1.0),)})


class Swords(unittest.TestCase):
    def test_flame_sword(self):
        skeleton, mesh = characters.build_sword("models/weapons2/wtflame")
        gla = Gla(skeleton.write())
        self.assertEqual(gla.name, "models/weapons2/wtflame/saber_w")
        self.assertEqual([(b["name"], b["parent"], b["flags"]) for b in gla.bones],
                         [("model_root", -1, 0), ("*blade1", 0, 1)])
        self.assertEqual(gla.num_frames, 1)
        blade_bolt = gla.bones[1]["base"]
        # the blade starts at the bolt and runs along its -X axis
        self.assertEqual([row[3] for row in blade_bolt], [0.0, 0.0, 4.5])
        self.assertEqual([round(-row[0], 6) for row in blade_bolt], [0.0, 0.0, 1.0])

        glm = Glm(mesh.write())
        self.assertEqual((glm.name, glm.anim_name), ("models/weapons2/wtflame/saber_w.glm", "models/weapons2/wtflame/saber_w"))
        self.assertEqual([(h["name"], h["shader"]) for h in glm.hierarchy],
                         [("hilt", "models/weapons2/wtflame/hilt"), ("blade", "models/weapons2/wtflame/blade")])
        hilt, blade = glm.lods[0]
        hilt_low, hilt_high = bounds([hilt])
        blade_low, blade_high = bounds([blade])
        # held at the origin: the grip is around it, the blade beyond the guard
        self.assertLess(hilt_low[2], -4.0)
        self.assertAlmostEqual(hilt_high[2], 4.5, places=5)
        self.assertAlmostEqual(blade_low[2], 4.5, places=5)
        self.assertAlmostEqual(blade_high[2], 34.5, places=5)     # 30 long
        self.assertAlmostEqual(blade_high[0], 1.25, places=5)
        self.assertAlmostEqual(blade_low[0], -1.25, places=5)
        self.assertLess(blade_high[1], 0.3)                       # thin
        for surface in (hilt, blade):
            self.assertEqual(surface["refs"], [0])
        # the tip is a single point on the blade's axis
        tips = {v["position"] for v in blade["verts"] if abs(v["position"][2] - 34.5) < 1e-4}
        self.assertEqual(tips, {(0.0, 0.0, 34.5)})

    def test_steel_sword_is_longer_and_narrower(self):
        _skeleton, mesh = characters.build_sword("models/weapons2/wtsteel", blade_length=31.0, blade_width=1.1)
        blade = Glm(mesh.write()).lods[0][1]
        low, high = bounds([blade])
        self.assertAlmostEqual(high[2], 35.5, places=5)
        self.assertAlmostEqual(high[0], 1.1, places=5)
        self.assertAlmostEqual(low[0], -1.1, places=5)


if __name__ == "__main__":
    unittest.main()
