"""Generated Ghoul2 characters for the test pack.

One humanoid rig is shared by the player (a wizard in a patchwork robe) and
the enemy (a skeleton). The rig carries the bone and bolt names the game
looks up on humanoids, and a set of generated animation clips. The game
refers to about 1500 animations by name; animation_cfg() maps every one of
them onto the nearest generated clip so that movement and sword combat
always find frames to play.

Everything here is authored with +X forward, +Y left, +Z up and the origin
24 units above the soles of the feet (the player's bounding box is
-24..+40). The engine draws Ghoul2 characters facing -Y, so the rig is
written out turned by MODEL_SPACE.

The rig's skeleton file lives in a directory whose name starts with
"_humanoid": the game enables its full humanoid behaviour (sword combat in
particular) only for skeletons under models/players/_humanoid*.
"""
import math
import re

from . import ghoul2 as g
from .ghoul2 import add, sub, scale, normalize, lerp, rot_x, rot_y, rot_z, mat_mul, Pose

# kept short: the engine also probes for "<rig>_<map name>" skeletons and paths are limited to 63 characters
RIG_NAME = "models/players/_humanoidwt/_humanoidwt"
RIG_DIR = "models/players/_humanoidwt"

# The game rotates these bones to aim the torso and head. It expresses the
# rotations in the bone's own axes and expects: X up, Y left, Z back.
SPINE_AXES = g.axes((0, 0, 1), (0, 1, 0), (-1, 0, 0))

MODEL_SPACE = g.rot_z(-90.0)

SHOULDER_Y = 7.0
SHOULDER_Z = 28.0
UPPER_ARM = 9.0
FOREARM = 9.0
HIP_Y = 3.5
HIP_Z = 6.0
KNEE_Z = -9.0
ANKLE_Z = -21.0
FLOOR_Z = -24.0
PALM_X = UPPER_ARM + FOREARM + 2.5


def build_rig():
    s = g.Skeleton(RIG_NAME, MODEL_SPACE)
    s.bone("model_root", None, (0, 0, 0))
    s.bone("pelvis", "model_root", (0, 0, HIP_Z), SPINE_AXES)
    s.bone("Motion", "model_root", (0, 0, 0))
    s.bone("lower_lumbar", "pelvis", (0, 0, 10), SPINE_AXES)
    s.bone("upper_lumbar", "lower_lumbar", (0, 0, 16), SPINE_AXES)
    s.bone("thoracic", "upper_lumbar", (0, 0, 22), SPINE_AXES)
    s.bone("cervical", "thoracic", (0, 0, 30), SPINE_AXES)
    s.bone("cranium", "cervical", (0, 0, 33), SPINE_AXES)
    # looking along the bolt's -Y axis, Z up
    s.bone("*head_eyes", "cranium", (3.4, 0, 37), g.axes((0, 1, 0), (-1, 0, 0), (0, 0, 1)), bolt=True)
    for side, sign in (("r", -1.0), ("l", 1.0)):
        y = sign * SHOULDER_Y
        s.bone(side + "humerus", "thoracic", (0, y, SHOULDER_Z))
        s.bone(side + "radius", side + "humerus", (UPPER_ARM, y, SHOULDER_Z))
        s.bone("*%s_arm_elbow" % side, side + "radius", (UPPER_ARM, y, SHOULDER_Z), bolt=True)
        s.bone(side + "hand", side + "radius", (UPPER_ARM + FOREARM, y, SHOULDER_Z))
        # held models are drawn in this bolt's space: the arm points along +X
        # and a held sword stands up along +Z
        s.bone("*%s_hand" % side, side + "hand", (PALM_X, y, SHOULDER_Z), bolt=True)
    for side, sign in (("r", -1.0), ("l", 1.0)):
        y = sign * HIP_Y
        s.bone(side + "femurYZ", "pelvis", (0, y, HIP_Z))
        s.bone(side + "tibia", side + "femurYZ", (0, y, KNEE_Z))
        s.bone("*hips_%s_knee" % side, side + "tibia", (0, y, KNEE_Z), bolt=True)
        s.bone(side + "talus", side + "tibia", (0, y, ANKLE_Z))
        # the bolt's -Y axis points down at the ground
        s.bone("*%s_leg_foot" % side, side + "talus", (1.5, y, FLOOR_Z),
               g.axes((1, 0, 0), (0, 0, 1), (0, -1, 0)), bolt=True)
    return s


# ---------------------------------------------------------------------- poses

def _arm(rig, pose, side, hand, blade=None, pole=(0.0, 0.0, -1.0)):
    """Two-bone IK: puts the wrist at `hand`; `blade` aims a held sword."""
    shoulder = rig.joint(pose, side + "humerus")
    to = sub(hand, shoulder)
    reach = min(g.length(to), UPPER_ARM + FOREARM - 0.05)
    direction = normalize(to)
    along = (UPPER_ARM ** 2 - FOREARM ** 2 + reach ** 2) / (2 * reach)
    out = math.sqrt(max(UPPER_ARM ** 2 - along ** 2, 0.0))
    bend = sub(pole, scale(direction, g.dot(pole, direction)))
    bend = normalize(bend) if g.length(bend) > 1e-4 else (0.0, 0.0, -1.0)
    elbow = add(shoulder, add(scale(direction, along), scale(bend, out)))
    wrist = add(shoulder, scale(direction, reach))
    forearm = normalize(sub(wrist, elbow))
    pose.abs[side + "humerus"] = g.look(sub(elbow, shoulder), (0, 0, 1))
    pose.abs[side + "radius"] = g.look(forearm, blade or (0, 0, 1))
    if blade:
        z = normalize(blade)
        x = sub(forearm, scale(z, g.dot(forearm, z)))
        x = normalize(x) if g.length(x) > 1e-3 else normalize(g.cross((0, 1, 0), z))
        pose.abs[side + "hand"] = g.axes(x, g.cross(z, x), z)


def _legs(pose, right_hip=0.0, right_knee=0.0, left_hip=0.0, left_knee=0.0, flat_feet=True):
    """Hip angle: positive swings the leg forward. Knee: positive bends it."""
    for side, hip, knee in (("r", right_hip, right_knee), ("l", left_hip, left_knee)):
        pose.rel[side + "femurYZ"] = rot_y(-hip)
        pose.rel[side + "tibia"] = rot_y(knee)
        if flat_feet:
            pose.rel[side + "talus"] = rot_y(hip - knee)


def _plant(pose, right_hip=0.0, right_knee=0.0, left_hip=0.0, left_knee=0.0, forward=0.0):
    """Poses the legs and lowers the hips until the longer leg reaches the floor."""
    _legs(pose, right_hip, right_knee, left_hip, left_knee)
    thigh, shin = HIP_Z - KNEE_Z, KNEE_Z - ANKLE_Z
    reach = max(thigh * math.cos(math.radians(hip)) + shin * math.cos(math.radians(knee - hip))
                for hip, knee in ((right_hip, right_knee), (left_hip, left_knee)))
    pose.offset["pelvis"] = (forward, 0.0, reach - (thigh + shin))


def _spine(pose, lean=0.0, twist=0.0, head=0.0, side=0.0):
    """lean: forward bend in degrees; twist: turn to the left; side: tilt left."""
    part = mat_mul(mat_mul(rot_z(twist / 3.0), rot_y(lean / 3.0)), rot_x(-side / 3.0))
    for bone in ("lower_lumbar", "upper_lumbar", "thoracic"):
        pose.rel[bone] = part
    pose.rel["cranium"] = mat_mul(rot_z(-twist * 0.6), rot_y(head - lean * 0.5))


# where the sword tip is, seen from behind the character: (left, up)
SWORD_POSITIONS = {
    "T_": (0.0, 1.0), "TR": (-0.7, 0.7), "_R": (-1.0, 0.0), "BR": (-0.7, -0.7),
    "B_": (0.0, -1.0), "BL": (0.7, -0.7), "_L": (1.0, 0.0), "TL": (0.7, 0.7),
}
READY_HAND = (9.5, -4.5, 20.5)
READY_BLADE = normalize((0.3, 0.3, 1.0))
REST_LEFT_HAND = (3.0, 9.5, 12.0)


def _sword_hand(position):
    left, up = SWORD_POSITIONS[position]
    return (7.0, -4.0 + 7.0 * left, 25.0 + 6.5 * up)


def _sword_blade(position):
    left, up = SWORD_POSITIONS[position]
    return normalize((-0.3 if up > 0 else 0.25, left, up))


def _stance(rig, hand, blade, twist=0.0, lean=4.0, crouch=0.0, left_hand=None):
    """Whole-body pose holding the sword: feet apart, knees soft."""
    pose = Pose()
    bend = 14.0 + crouch * 9.0
    _plant(pose, right_hip=bend * 0.4 - 8.0, right_knee=bend, left_hip=bend * 0.4 + 10.0, left_knee=bend)
    _spine(pose, lean=lean, twist=twist)
    _arm(rig, pose, "r", hand, blade, pole=(-0.2, -0.6, -1.0))
    _arm(rig, pose, "l", left_hand or REST_LEFT_HAND, pole=(-1.0, 0.5, -0.3))
    return pose


def _bezier(a, b, c, t):
    return add(add(scale(a, (1 - t) ** 2), scale(b, 2 * t * (1 - t))), scale(c, t * t))


def _ease(t):
    return t * t * (3.0 - 2.0 * t)


class Clips:
    """Builds animation clips into the rig and remembers where they are."""

    def __init__(self, rig):
        self.rig = rig
        self.table = {}     # name -> (first frame, frame count, loop frame, fps)

    def add(self, name, poses, fps=20, loop=False):
        first = len(self.rig.frames)
        for pose in poses:
            self.rig.add_frame(pose)
        self.table[name] = (first, len(poses), 0 if loop else -1, fps)

    # ---- sword work

    def ready_pose(self, t=0.0):
        breathe = math.sin(2 * math.pi * t)
        hand = add(READY_HAND, (0.0, 0.0, 0.35 * breathe))
        return _stance(self.rig, hand, READY_BLADE, lean=4.0 + 0.8 * breathe)

    def sword_point(self, code):
        """(hand, blade direction, twist) for a position code or a ready stance."""
        if code in SWORD_POSITIONS:
            return _sword_hand(code), _sword_blade(code), 22.0 * SWORD_POSITIONS[code][0]
        return READY_HAND, READY_BLADE, 0.0

    def sword_move(self, name, start, end, frames, through_front, fps=20):
        if name in self.table:
            return
        hand_a, blade_a, twist_a = self.sword_point(start)
        hand_b, blade_b, twist_b = self.sword_point(end)
        poses = []
        for i in range(frames):
            t = _ease(i / (frames - 1.0))
            if through_front:
                # the blade sweeps from one side to the other across the front
                hand = _bezier(hand_a, (16.5, -3.0, 24.0), hand_b, t)
                blade = normalize(_bezier(blade_a, (1.5, 0.0, 0.1), blade_b, t))
                lunge = math.sin(math.pi * t)
                poses.append(_stance(self.rig, hand, blade, twist=twist_a + (twist_b - twist_a) * t,
                                     lean=4.0 + 9.0 * lunge, crouch=lunge))
            else:
                hand = lerp(hand_a, hand_b, t)
                blade = normalize(add(lerp(blade_a, blade_b, t), (0.45 * math.sin(math.pi * t), 0.0, 0.0)))
                poses.append(_stance(self.rig, hand, blade, twist=twist_a + (twist_b - twist_a) * t))
        self.add(name, poses, fps)

    def parry(self, name, position):
        if name in self.table:
            return
        left, up = SWORD_POSITIONS[position]
        hand = (11.5, -3.0 + 5.5 * left, 24.0 + 5.0 * up)
        if abs(left) < 0.1:
            blade = (0.1, 1.0, 0.25 * up)              # level, across the body
        elif abs(up) < 0.1:
            blade = (0.15, -0.15 * left, 1.0)          # upright at the side
        else:
            blade = (0.1, -0.75 * left, 0.9 * up)      # diagonal, tip towards the middle
        blade = normalize(blade)
        poses = []
        for i in range(5):
            t = _ease(min(1.0, i / 2.0))
            poses.append(_stance(self.rig, lerp(READY_HAND, hand, t),
                                 normalize(lerp(READY_BLADE, blade, t)), twist=10.0 * left * t))
        self.add(name, poses)

    # ---- everything else

    def build_basic(self):
        rig = self.rig
        self.add("stand", [self.ready_pose(i / 16.0) for i in range(16)], fps=10, loop=True)

        def stride(phase, hip, knee, lean, reach, hand_low):
            s, c = math.sin(phase), math.cos(phase)
            pose = Pose()
            _plant(pose, right_hip=hip * s, right_knee=knee * max(0.0, c) + 6.0,
                   left_hip=-hip * s, left_knee=knee * max(0.0, -c) + 6.0)
            _spine(pose, lean=lean, twist=-5.0 * s)
            _arm(rig, pose, "r", add(READY_HAND, (1.0 - reach * s, 0.0, -hand_low)), READY_BLADE,
                 pole=(-0.2, -0.6, -1.0))
            _arm(rig, pose, "l", add(REST_LEFT_HAND, (reach * 2.5 * s, 0.0, 0.0)), pole=(-1.0, 0.5, -0.3))
            return pose

        walk = [stride(2 * math.pi * i / 16, 24.0, 34.0, 4.0, 1.0, 0.0) for i in range(16)]
        run = [stride(2 * math.pi * i / 12, 40.0, 62.0, 13.0, 2.0, 1.5) for i in range(12)]
        self.add("walk", walk, fps=20, loop=True)
        self.add("walkback", walk[::-1], fps=20, loop=True)
        self.add("run", run, fps=22, loop=True)
        self.add("runback", run[::-1], fps=22, loop=True)

        def squat(depth, lean=10.0):
            pose = Pose()
            thigh, shin = 70.0 * depth, 110.0 * depth
            drop = (HIP_Z - ANKLE_Z) - (15.0 * math.cos(math.radians(thigh))
                                        + 12.0 * math.cos(math.radians(shin - thigh)))
            back = 15.0 * math.sin(math.radians(thigh)) - 12.0 * math.sin(math.radians(shin - thigh))
            pose.offset["pelvis"] = (-back, 0.0, -drop)
            _legs(pose, right_hip=thigh, right_knee=shin, left_hip=thigh, left_knee=shin)
            _spine(pose, lean=lean * depth + 4.0)
            _arm(rig, pose, "r", add(READY_HAND, (0.0, 0.0, -drop * 0.8)), READY_BLADE, pole=(-0.2, -0.6, -1.0))
            _arm(rig, pose, "l", add(REST_LEFT_HAND, (2.0, 0.0, -drop * 0.5)), pole=(-1.0, 0.5, -0.3))
            return pose

        self.add("crouch", [squat(1.0)] * 2, fps=5, loop=True)
        self.add("crouchdown", [squat(_ease(i / 4.0)) for i in range(5)])
        self.add("crouchup", [squat(_ease(1.0 - i / 4.0)) for i in range(5)])

        def airborne(tuck):
            pose = Pose()
            _legs(pose, right_hip=38.0 * tuck, right_knee=64.0 * tuck, left_hip=14.0 * tuck,
                  left_knee=44.0 * tuck, flat_feet=False)
            _spine(pose, lean=6.0 * tuck)
            _arm(rig, pose, "r", add(READY_HAND, (0.0, -1.5 * tuck, 4.0 * tuck)), READY_BLADE,
                 pole=(-0.2, -0.6, -1.0))
            _arm(rig, pose, "l", add(REST_LEFT_HAND, (1.0, 2.0 * tuck, 9.0 * tuck)), pole=(-1.0, 0.5, -0.3))
            return pose

        self.add("jump", [squat(0.35), squat(0.2), airborne(0.3), airborne(0.7), airborne(1.0), airborne(1.0)])
        self.add("inair", [airborne(1.0)] * 2, fps=5, loop=True)
        self.add("land", [airborne(0.6), squat(0.45), squat(0.35), squat(0.2), squat(0.08), self.ready_pose()])
        self.add("roll", [squat(0.9, lean=40.0)] * 2 + [squat(1.0, lean=60.0)] * 6 + [squat(0.5), squat(0.2)])

        def flinch(amount):
            pose = self.ready_pose()
            _spine(pose, lean=4.0 - 16.0 * amount, twist=8.0 * amount, head=-12.0 * amount)
            _arm(rig, pose, "r", add(READY_HAND, (-2.0 * amount, -1.0 * amount, 1.0)), READY_BLADE,
                 pole=(-0.2, -0.6, -1.0))
            _arm(rig, pose, "l", add(REST_LEFT_HAND, (1.0, 3.0 * amount, 6.0 * amount)), pole=(-1.0, 0.5, -0.3))
            return pose

        self.add("pain", [flinch(a) for a in (0.0, 0.7, 1.0, 0.8, 0.4, 0.0)])

        def fallen(amount):
            """Topples backwards, pivoting on the heels, and ends flat on the floor."""
            pose = Pose()
            angle = 90.0 * amount
            rotation = rot_y(-angle)
            pivot_to_pelvis = sub((-2.0, 0.0, FLOOR_Z), rig.position("pelvis"))
            pose.abs["pelvis"] = rotation
            pose.offset["pelvis"] = add(sub(pivot_to_pelvis, g.mat_vec(rotation, pivot_to_pelvis)),
                                        (0.0, 0.0, 3.5 * amount))
            for side, sign in (("r", -1.0), ("l", 1.0)):
                pose.rel[side + "femurYZ"] = mat_mul(rot_x(-sign * 9.0 * amount), rot_y(-6.0 * amount))
                pose.rel[side + "tibia"] = rot_y(12.0 * amount)
                # arms fall away to the sides
                pose.rel[side + "humerus"] = mat_mul(rot_z(sign * 70.0 * amount), rot_y(70.0 * (1.0 - amount) - 20.0))
                pose.rel[side + "radius"] = rot_z(sign * 15.0 * amount)
            pose.rel["cranium"] = rot_y(-10.0 * amount)
            return pose

        fall = [fallen(a) for a in (0.0, 0.04, 0.12, 0.25, 0.42, 0.62, 0.82, 0.96, 1.0, 0.985, 1.0, 1.0)]
        self.add("death", fall, fps=18)
        self.add("dead", [fallen(1.0)] * 2, fps=5, loop=True)
        self.add("getup", fall[::-1], fps=14)


# ----------------------------------------------------------- animation.cfg

_SWORD_ANIM = re.compile(r"^BOTH_([ATSRBDPKVH])[1-7]_(..)_(..)$")
# going down into a crouch; every other animation with CROUCH in its name is
# played while crouched, or (UNCROUCH) on the way up
_CROUCH_DOWN = re.compile(r"^BOTH_CROUCH\d$")
_KEYWORDS = (
    # first match wins
    (("DEADFLOP", "DEAD", "LYINGDEATH"), "dead"),
    (("DEATH", "DISMEMBER", "DIVE"), "death"),
    (("GETUP", "RISE", "STANDUP"), "getup"),
    (("KNOCKDOWN", "PLUMMET", "SLEEP", "LYING", "RELEASED", "FLUMP"), "death"),
    (("PAIN", "CHOKE", "STUMBLE", "SONICPAIN", "ELECTRO"), "pain"),
    (("ROLL", "BUTTERFLY", "CARTWHEEL", "ARIAL"), "roll"),
    (("INAIR", "FALLING", "HANG", "JETPACK", "WALL_RUN", "SWIM"), "inair"),
    (("LAND",), "land"),
    (("JUMP", "FLIP", "LEAP", "HOP", "DODGE", "BOUNCE"), "jump"),
    (("UNCROUCH",), "crouchup"),
    (("CROUCH", "KNEEL", "KNEES", "SIT", "MEDITATE", "COWER"), "crouch"),
    (("RUNBACK",), "runback"),
    (("WALKBACK",), "walkback"),
    (("RUN", "SPRINT", "STRAFE", "TURBO"), "run"),
    (("WALK", "STEP", "PACE"), "walk"),
)


def animation_cfg(clips, anim_names):
    """Maps every animation name the game knows onto a generated clip."""
    lines = ["// generated: every animation the game can ask for, mapped onto the test rig's clips\n"]
    for name in anim_names:
        clip = None
        match = _SWORD_ANIM.match(name)
        if match:
            kind, a, b = match.groups()
            if kind == "A":                      # attack: a full swing across the front
                clip = "swing_%s_%s" % (a, b)
                clips.sword_move(clip, a, b, 9, True, fps=20)
            elif kind == "T":                    # transition between two attacks
                clip = "move_%s_%s" % (a, b)
                clips.sword_move(clip, a, b, 5, False)
            elif kind == "S":                    # from the ready stance to the start of an attack
                clip = "move_S1_%s" % b
                clips.sword_move(clip, "S1", b, 4, False)
            elif kind in "RVBD":                 # back to the ready stance (return, bounce, deflect)
                clip = "move_%s_S1" % a
                clips.sword_move(clip, a, "S1", 5, False)
            elif b in SWORD_POSITIONS:           # parries and their knock-aways
                clip = "parry_%s" % b
                clips.parry(clip, b)
        elif name.startswith("BOTH_") and any(k in name for k in ("ATTACK", "MELEE", "LUNGE", "STAB", "SLASH",
                                                                    "SPIN", "KATA", "FJSS", "KICK", "SWEEP")):
            clip = "swing_TR_BL"
            clips.sword_move(clip, "TR", "BL", 9, True)
        elif _CROUCH_DOWN.match(name):
            clip = "crouchdown"
        elif name.startswith(("BOTH_", "LEGS_")):
            for keywords, target in _KEYWORDS:
                if any(k in name for k in keywords):
                    clip = target
                    break
        first, count, loop, fps = clips.table[clip or "stand"]
        lines.append("%s\t%d\t%d\t%d\t%d\n" % (name, first, count, loop, fps))
    text = "".join(lines)
    assert len(text) < 79000, "animation.cfg is too long for the game's parser (%d bytes)" % len(text)
    return text


def read_anim_names(anims_h):
    """Animation names in enum order from code/game/anims.h."""
    names, inside = [], False
    with open(anims_h, "r", encoding="latin-1") as f:
        for line in f:
            line = line.split("//")[0].strip()
            if line.startswith("typedef enum"):
                inside = True
            elif inside and line.startswith("MAX_ANIMATIONS"):
                break
            elif inside:
                match = re.match(r"^([A-Z][A-Z0-9_]+)\s*,", line)
                if match:
                    names.append(match.group(1))
    assert len(names) > 1000, "could not read animation names from " + anims_h
    return names


# -------------------------------------------------------------------- wizard

WIZARD_DIR = "models/players/wtwizard"


def _spine_weights(position):
    """Blends the torso across the spine bones by height."""
    z = position[2]
    stops = ((8.0, "pelvis"), (11.0, "lower_lumbar"), (17.0, "upper_lumbar"), (23.0, "thoracic"))
    if z <= stops[0][0]:
        return "pelvis"
    for (z0, b0), (z1, b1) in zip(stops, stops[1:]):
        if z <= z1:
            t = (z - z0) / (z1 - z0)
            return ((b0, 1.0 - t), (b1, t))
    return "thoracic"


def _skirt_weights(position):
    """The robe's skirt follows the hips, and the legs more towards the hem."""
    _x, y, z = position
    t = max(0.0, min(1.0, (HIP_Z + 2.0 - z) / (HIP_Z + 2.0 - (FLOOR_Z + 2.0))))
    leg = 0.6 * t
    right = leg * max(0.0, min(1.0, 0.5 - y / 7.0))
    left = leg * max(0.0, min(1.0, 0.5 + y / 7.0))
    return (("pelvis", 1.0 - right - left), ("rfemurYZ", right), ("lfemurYZ", left))


def _sleeve_weights(side):
    def weights(position):
        x = position[0]
        if x < 2.5:
            t = max(0.0, x / 2.5)
            return (("thoracic", 0.5 * (1.0 - t)), (side + "humerus", 0.5 + 0.5 * t))
        if x < UPPER_ARM - 1.5:
            return side + "humerus"
        if x < UPPER_ARM + 1.5:
            t = (x - (UPPER_ARM - 1.5)) / 3.0
            return ((side + "humerus", 1.0 - t), (side + "radius", t))
        return side + "radius"
    return weights


def build_wizard(rig):
    mesh = g.Mesh(WIZARD_DIR + "/model.glm", rig)
    robe, skin = WIZARD_DIR + "/robe", WIZARD_DIR + "/skin"
    oval = (((0.86, 0, 0), (0, 1.18, 0), (0, 0, 1)), g.ZERO)   # bodies are wider than deep

    # robe: a long skirt, then the torso
    hips = mesh.surface("hips", robe)
    hips.add(g.lathe([(9.4, FLOOR_Z + 1.5), (8.6, -16.0), (7.4, -6.0), (6.2, 3.0), (5.4, 8.0)],
                     segments=14, uv=(0.0, 0.0, 2.0, 1.0)), _skirt_weights, oval)
    torso = mesh.surface("torso", robe)
    torso.add(g.lathe([(5.4, 8.0), (5.6, 14.0), (6.3, 21.0), (6.1, 26.0), (4.4, 29.0), (2.3, 30.5)],
                      segments=14, uv=(0.0, 0.25, 2.0, 1.0)), _spine_weights, oval)

    # sleeves widen into cuffs; hands poke out
    for side, sign in (("r", -1.0), ("l", 1.0)):
        y = sign * SHOULDER_Y
        arm = mesh.surface(side + "_arm", robe)
        arm.add(g.lathe([(3.0, -0.5), (2.9, 4.0), (3.0, UPPER_ARM), (3.6, 14.0), (4.6, UPPER_ARM + FOREARM - 0.5)],
                        segments=9, uv=(0.0, 0.0, 1.0, 0.75), cap_bottom=True),
                _sleeve_weights(side), g.along((0.0, y, SHOULDER_Z), (1.0, y, SHOULDER_Z)))
        hand = mesh.surface(side + "_hand", skin)
        geometry, transform = g.limb((UPPER_ARM + FOREARM - 2.5, y, SHOULDER_Z), (PALM_X + 1.6, y, SHOULDER_Z),
                                     1.3, 1.1, segments=7, bulge=0.5)
        hand.add(geometry, side + "hand", transform)

    # head, nose, long beard, pointed hat
    head = mesh.surface("head", skin)
    head.add(g.sphere(3.7, segments=12, rings=8, squash=1.08), "cranium", (g.IDENTITY, (0.6, 0.0, 36.6)))
    head.add(g.box((3.6, -0.7, 35.4), (5.4, 0.7, 37.3), uv=(0.0, 0.0, 0.2, 0.2)), "cranium")   # nose
    face = mesh.surface("head_face", WIZARD_DIR + "/beard")
    for sign in (-1.0, 1.0):
        # bushy eyebrows and a moustache, in the beard's white
        face.add(g.box((3.5, sign * 0.5, 38.3), (4.5, sign * 2.5, 38.9)), "cranium")
        face.add(g.box((3.9, sign * 0.1, 34.5), (4.9, sign * 2.6, 35.3)), "cranium")
    eyes = mesh.surface("head_eyes", WIZARD_DIR + "/eye")
    for sign in (-1.0, 1.0):
        eyes.add(g.box((3.75, sign * 1.0, 37.3), (4.25, sign * 2.0, 38.1)), "cranium")
    geometry, transform = g.limb((0.0, 0.0, 30.0), (0.3, 0.0, 34.0), 1.7, 1.9, segments=8)
    head.add(geometry, (("cervical", 0.6), ("cranium", 0.4)), transform)

    beard = mesh.surface("head_beard", WIZARD_DIR + "/beard")
    beard.add(g.lathe([(0.3, 0.0), (1.7, 3.0), (3.0, 7.0), (3.6, 10.0), (3.2, 11.2)], segments=9, cap_top=True),
              lambda p: (("cranium", 0.75), ("thoracic", 0.25)) if p[2] < 29.0 else "cranium",
              (mat_mul(rot_y(10.0), ((0.75, 0, 0), (0, 1.1, 0), (0, 0, 1))), (2.6, 0.0, 24.2)))

    hat = mesh.surface("head_hat", WIZARD_DIR + "/hat")
    tilt = rot_y(-9.0)
    hat.add(g.lathe([(8.6, 0.0), (4.3, 0.9), (3.9, 2.2), (2.6, 8.0), (1.3, 13.0), (0.1, 17.5)],
                    segments=12, uv=(0.0, 0.0, 2.0, 1.0)), "cranium", (tilt, (0.2, 0.0, 39.0)))
    hat.add(g.lathe([(4.3, 0.9), (8.6, 0.0)], segments=12, uv=(0.0, 0.8, 2.0, 1.0)),
            "cranium", (tilt, (0.2, 0.0, 38.9)))   # underside of the brim

    # legs and shoes show below the hem when he walks
    for side, sign in (("r", -1.0), ("l", 1.0)):
        y = sign * HIP_Y
        leg = mesh.surface(side + "_leg", WIZARD_DIR + "/shoe")
        geometry, transform = g.limb((0.0, y, HIP_Z), (0.0, y, KNEE_Z), 2.3, 1.9, segments=7)
        leg.add(geometry, side + "femurYZ", transform)
        geometry, transform = g.limb((0.0, y, KNEE_Z), (0.0, y, ANKLE_Z), 1.9, 1.5, segments=7)
        leg.add(geometry, side + "tibia", transform)
        leg.add(g.box((-2.2, y - 1.9, FLOOR_Z), (5.6, y + 1.9, ANKLE_Z + 0.6)), side + "talus")
        geometry, transform = g.limb((5.0, y, FLOOR_Z + 1.0), (7.6, y, FLOOR_Z + 3.2), 1.5, 0.3, segments=6)
        leg.add(geometry, side + "talus", transform)   # curled toe
    return mesh


# ------------------------------------------------------------------ skeleton

SKELETON_DIR = "models/players/wtskeleton"


def _spine_bone(z):
    if z < 10.0:
        return "pelvis"
    if z < 16.0:
        return "lower_lumbar"
    if z < 22.0:
        return "upper_lumbar"
    return "thoracic"


def _long_bone(surface, bone, start, end, shaft, knob_start, knob_end):
    """A shaft with a knob at each end, all moving with one bone."""
    geometry, transform = g.limb(start, end, shaft, shaft, segments=6)
    surface.add(geometry, bone, transform)
    for centre, radius in ((start, knob_start), (end, knob_end)):
        if radius:
            surface.add(g.sphere(radius, segments=7, rings=4), bone, (g.IDENTITY, centre))


def build_skeleton(rig):
    """The enemy: a walking skeleton on the shared rig. Every piece is
    rigid and follows a single bone."""
    mesh = g.Mesh(SKELETON_DIR + "/model.glm", rig)
    bone, dark = SKELETON_DIR + "/bone", SKELETON_DIR + "/dark"

    # pelvis: a bar between the hip joints with two flared blades
    hips = mesh.surface("hips", bone)
    hips.add(g.box((-1.4, -HIP_Y - 0.6, HIP_Z - 0.2), (1.4, HIP_Y + 0.6, HIP_Z + 1.8)), "pelvis")
    for sign in (-1.0, 1.0):
        hips.add(g.sphere(2.6, segments=8, rings=5, squash=0.9), "pelvis",
                 (((0.55, 0, 0), (0, 1, 0), (0, 0, 1)), (-0.6, sign * 3.6, HIP_Z + 2.6)))
    hips.add(g.box((-1.6, -0.9, HIP_Z + 1.0), (-0.2, 0.9, HIP_Z + 3.6)), "pelvis")   # sacrum

    # spine: a stack of vertebrae up to the neck, and a breastbone
    torso = mesh.surface("torso", bone)
    z = 8.6
    while z < 29.5:
        torso.add(g.box((-1.5, -0.95, z), (0.1, 0.95, z + 1.35)), _spine_bone(z))
        torso.add(g.box((-2.3, -0.3, z + 0.3), (-1.5, 0.3, z + 1.0)), _spine_bone(z))
        z += 1.9
    torso.add(g.box((3.3, -0.9, 18.6), (4.1, 0.9, 27.8)), "thoracic")
    for sign in (-1.0, 1.0):
        # collar bones out to the shoulders
        geometry, transform = g.limb((3.4, sign * 0.6, 27.6), (0.4, sign * (SHOULDER_Y - 0.6), SHOULDER_Z + 0.4),
                                     0.55, 0.5, segments=5)
        torso.add(geometry, "thoracic", transform)

    # ribs: five arcs a side from the spine round to the breastbone
    for side, sign in (("r", -1.0), ("l", 1.0)):
        ribs = mesh.surface("torso_ribs_" + side, bone)
        for z, width in ((17.4, 0.78), (19.8, 0.92), (22.2, 1.0), (24.6, 0.94), (27.0, 0.8)):
            points = []
            for step in range(5):
                angle = math.radians(180.0 - step * 38.0)
                points.append((0.9 + 3.3 * math.cos(angle), sign * 5.7 * width * math.sin(angle),
                               z - 0.5 * math.sin(angle)))
            points[-1] = (3.4, sign * 0.8, z - 0.9)
            for a, b in zip(points, points[1:]):
                geometry, transform = g.limb(a, b, 0.42, 0.42, segments=4)
                ribs.add(geometry, "thoracic" if z >= 22.0 else "upper_lumbar", transform)

    # arms: one bone above the elbow, two below, a bony hand
    for side, sign in (("r", -1.0), ("l", 1.0)):
        y = sign * SHOULDER_Y
        elbow, wrist = UPPER_ARM, UPPER_ARM + FOREARM
        arm = mesh.surface(side + "_arm", bone)
        _long_bone(arm, side + "humerus", (0.0, y, SHOULDER_Z), (elbow, y, SHOULDER_Z), 0.65, 1.25, 1.0)
        for offset, radius in ((0.55, 0.42), (-0.55, 0.36)):
            geometry, transform = g.limb((elbow, y, SHOULDER_Z + offset), (wrist, y, SHOULDER_Z + offset * 0.7),
                                         radius, radius, segments=5)
            arm.add(geometry, side + "radius", transform)
        arm.add(g.sphere(0.8, segments=6, rings=4), side + "radius", (g.IDENTITY, (wrist, y, SHOULDER_Z)))
        hand = mesh.surface(side + "_hand", bone)
        hand.add(g.box((wrist + 0.2, y - 1.0, SHOULDER_Z - 0.5), (wrist + 2.0, y + 1.0, SHOULDER_Z + 0.5)), side + "hand")
        for finger in (-0.75, 0.0, 0.75):
            geometry, transform = g.limb((wrist + 2.0, y + finger, SHOULDER_Z), (wrist + 3.9, y + finger, SHOULDER_Z - 0.9),
                                         0.26, 0.2, segments=4)
            hand.add(geometry, side + "hand", transform)

    # skull: cranium, jaw, dark eye sockets and nose, a row of teeth
    head = mesh.surface("head", bone)
    head.add(g.sphere(3.6, segments=12, rings=8, squash=1.08), "cranium", (g.IDENTITY, (0.5, 0.0, 37.0)))
    head.add(g.box((0.4, -2.3, 32.9), (4.0, 2.3, 34.3)), "cranium")                # jaw
    head.add(g.box((2.2, -2.5, 34.3), (4.2, 2.5, 35.6)), "cranium")                # cheeks
    head.add(g.box((3.7, -1.9, 34.0), (4.35, 1.9, 34.6), uv=(0.0, 0.0, 4.0, 0.25)), "cranium")   # teeth
    z = 30.2
    while z < 33.0:
        head.add(g.box((-1.3, -0.8, z), (0.1, 0.8, z + 1.1)), "cervical")
        z += 1.5
    sockets = mesh.surface("head_eyes", dark)
    for sign in (-1.0, 1.0):
        sockets.add(g.box((3.2, sign * 0.55, 36.5), (4.12, sign * 2.35, 38.3)), "cranium")
    sockets.add(g.box((3.6, -0.45, 35.2), (4.3, 0.45, 36.2)), "cranium")             # nose
    sockets.add(g.box((3.75, -1.7, 34.22), (4.4, 1.7, 34.38)), "cranium")            # gap between the teeth

    # legs: thigh bone, two shin bones, a long flat foot
    for side, sign in (("r", -1.0), ("l", 1.0)):
        y = sign * HIP_Y
        leg = mesh.surface(side + "_leg", bone)
        _long_bone(leg, side + "femurYZ", (0.0, y, HIP_Z), (0.0, y, KNEE_Z), 0.8, 1.3, 1.25)
        for offset, radius in ((0.5, 0.55), (-0.7, 0.36)):
            geometry, transform = g.limb((offset, y, KNEE_Z), (offset * 0.6, y, ANKLE_Z), radius, radius * 0.9, segments=5)
            leg.add(geometry, side + "tibia", transform)
        leg.add(g.sphere(0.95, segments=6, rings=4), side + "tibia", (g.IDENTITY, (0.0, y, ANKLE_Z)))
        leg.add(g.box((-1.8, y - 1.0, FLOOR_Z), (0.6, y + 1.0, ANKLE_Z - 0.4)), side + "talus")    # heel
        for toe in (-0.7, 0.0, 0.7):
            geometry, transform = g.limb((0.4, y + toe, FLOOR_Z + 1.4), (5.4, y + toe * 1.5, FLOOR_Z + 0.4),
                                         0.4, 0.3, segments=4)
            leg.add(geometry, side + "talus", transform)
    return mesh


# -------------------------------------------------------------------- swords

def build_sword(directory, blade_length=30.0, blade_width=1.25):
    """A sword as a weapon model: grip at the origin, blade along +Z.

    Returns (skeleton, mesh). The game takes the blade's position and
    direction from the "*blade1" bolt: its origin is the base of the blade
    and its -X axis points along it.
    """
    name = directory + "/saber_w"
    skeleton = g.Skeleton(name)
    skeleton.bone("model_root", None, (0, 0, 0))
    skeleton.bone("*blade1", "model_root", (0, 0, 4.5), g.axes((0, 0, -1), (0, 1, 0), (1, 0, 0)), bolt=True)
    skeleton.add_frame(Pose())

    mesh = g.Mesh(name + ".glm", skeleton)
    hilt = mesh.surface("hilt", directory + "/hilt")
    hilt.add(g.lathe([(0.5, -4.6), (1.1, -4.0), (0.8, -3.2), (0.75, 3.4)], segments=7, cap_bottom=True),
             "model_root")
    hilt.add(g.box((-0.8, -3.6, 3.4), (0.8, 3.6, 4.5)), "model_root")
    blade = mesh.surface("blade", directory + "/blade")
    half = blade_width
    tip = 4.5 + blade_length
    blade.add(g.box((-half, -0.22, 4.5), (half, 0.22, tip - 3.0), uv=(0.0, 0.1, 1.0, 1.0)), "model_root")
    # the point: a wedge closing to the tip
    verts = [((-half, 0.0, tip - 3.0), (-0.7, 0.0, 0.7), (0.0, 0.1)), ((half, 0.0, tip - 3.0), (0.7, 0.0, 0.7), (1.0, 0.1)),
             ((0.0, 0.22, tip - 3.0), (0.0, 1.0, 0.2), (0.5, 0.1)), ((0.0, -0.22, tip - 3.0), (0.0, -1.0, 0.2), (0.5, 0.1)),
             ((0.0, 0.0, tip), (0.0, 0.0, 1.0), (0.5, 0.0))]
    blade.add((verts, [(0, 4, 2), (2, 4, 1), (1, 4, 3), (3, 4, 0)]), "model_root")
    return skeleton, mesh
