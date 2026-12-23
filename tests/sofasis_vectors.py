"""Frozen frames and replies of Sofasis Home 1.1.5 and Sofasis Home Bluetooth 1.1.4.

Each row is the app's action, the integration's codec call and the exact JSON text.
Both apps build the same text. Addresses and replies are sample inputs.
"""

MAIN = "AA:BB:CC:DD:EE:01"
UNIT = "AA:BB:CC:DD:EE:02"

# (action, codec function, arguments, frame)
HOME: tuple[tuple[str, str, tuple[object, ...], bytes], ...] = (
    ("connect: request device list", "list_units", (1,), b'{"id":1,"op":"GET_LIST"}'),
    ("main unit Forward pressed", "movement", (2, "FWD"),
     b'{"id":2,"t":"MASTER","ch":"MOTOR1","act":"FWD"}'),
    ("main unit button released", "movement", (3, "STOP"),
     b'{"id":3,"t":"MASTER","ch":"MOTOR1","act":"STOP"}'),
    ("main unit Reverse pressed", "movement", (4, "REV"),
     b'{"id":4,"t":"MASTER","ch":"MOTOR1","act":"REV"}'),
    ("node Forward pressed", "movement", (5, "FWD", UNIT),
     b'{"id":5,"t":"NODE","ch":"MOTOR1","act":"FWD","mac":"AA:BB:CC:DD:EE:02"}'),
    ("node Reverse pressed", "movement", (6, "REV", UNIT),
     b'{"id":6,"t":"NODE","ch":"MOTOR1","act":"REV","mac":"AA:BB:CC:DD:EE:02"}'),
    ("node button released", "movement", (7, "STOP", UNIT),
     b'{"id":7,"t":"NODE","ch":"MOTOR1","act":"STOP","mac":"AA:BB:CC:DD:EE:02"}'),
    ("main unit voice open", "movement", (8, "FWD", None, 8000),
     b'{"id":8,"t":"MASTER","ch":"MOTOR1","act":"FWD","dur":8000}'),
    ("node voice close for 5 seconds", "movement", (9, "REV", UNIT, 5000),
     b'{"id":9,"t":"NODE","ch":"MOTOR1","act":"REV","mac":"AA:BB:CC:DD:EE:02","dur":5000}'),
)
BLUETOOTH: tuple[tuple[str, str, tuple[object, ...], bytes], ...] = (
    ("Request device list", "list_units", (1,), bytes.fromhex("7b226964223a312c226f70223a224745545f4c495354227d")),
    ("Main unit forward", "movement", (2, "FWD"), bytes.fromhex(
        "7b226964223a322c2274223a224d4153544552222c226368223a224d4f544f5231222c22616374223a22465744227d")),
    ("Main unit reverse", "movement", (3, "REV"), bytes.fromhex(
        "7b226964223a332c2274223a224d4153544552222c226368223a224d4f544f5231222c22616374223a22524556227d")),
    ("Main unit stop", "movement", (4, "STOP"), bytes.fromhex(
        "7b226964223a342c2274223a224d4153544552222c226368223a224d4f544f5231222c22616374223a2253544f50227d")),
    ("Node forward", "movement", (5, "FWD", MAIN), bytes.fromhex(
        "7b226964223a352c2274223a224e4f4445222c226368223a224d4f544f5231222c22616374223a22465744222c226d6163223a"
        "2241413a42423a43433a44443a45453a3031227d")),
    ("Node reverse", "movement", (6, "REV", MAIN), bytes.fromhex(
        "7b226964223a362c2274223a224e4f4445222c226368223a224d4f544f5231222c22616374223a22524556222c226d6163223a"
        "2241413a42423a43433a44443a45453a3031227d")),
    ("Node stop", "movement", (7, "STOP", MAIN), bytes.fromhex(
        "7b226964223a372c2274223a224e4f4445222c226368223a224d4f544f5231222c22616374223a2253544f50222c226d616322"
        "3a2241413a42423a43433a44443a45453a3031227d")),
    ("Main unit timed forward", "movement", (8, "FWD", None, 8000), bytes.fromhex(
        "7b226964223a382c2274223a224d4153544552222c226368223a224d4f544f5231222c22616374223a22465744222c22647572"
        "223a383030307d")),
    ("Main unit timed reverse", "movement", (9, "REV", None, 8000), bytes.fromhex(
        "7b226964223a392c2274223a224d4153544552222c226368223a224d4f544f5231222c22616374223a22524556222c22647572"
        "223a383030307d")),
    ("Node timed forward, 5 s", "movement", (10, "FWD", MAIN, 5000), bytes.fromhex(
        "7b226964223a31302c2274223a224e4f4445222c226368223a224d4f544f5231222c22616374223a22465744222c226d616322"
        "3a2241413a42423a43433a44443a45453a3031222c22647572223a353030307d")),
    ("Node timed reverse, 5 s", "movement", (11, "REV", MAIN, 5000), bytes.fromhex(
        "7b226964223a31312c2274223a224e4f4445222c226368223a224d4f544f5231222c22616374223a22524556222c226d616322"
        "3a2241413a42423a43433a44443a45453a3031222c22647572223a353030307d")),
)

UNIT_LIST = (
    b'{"devices":[{"mac":"aa:bb:cc:dd:ee:01","code":"G-EE01","name":"Sofasis-G","role":"MASTER",'
    b'"online":true,"relay":"IDLE","led":false,"cs":true,"end":"REV"},'
    b'{"mac":"AA:BB:CC:DD:EE:02","code":"N-EE02","role":"NODE","online":false,"relay":"FWD"},'
    b'{"mac":"aa:bb:cc:dd:ee:02"},{"mac":""}]}'
)
ACCEPTED = b'{"ev":"ACK","mac":"aa:bb:cc:dd:ee:01","status":"ACCEPTED","relay":"FWD"}'
BUSY = b'{"ev":"ACK","mac":"AA:BB:CC:DD:EE:01","status":"REJECTED_BUSY","busy":"HANDSET"}'
DONE = b'{"ev":"MOTOR_DONE","mac":"AA:BB:CC:DD:EE:02","relay":"IDLE","reason":"END_REACHED","end":"FWD","run":7350}'
OFFLINE = b'{"ev":"STATE","mac":"AA:BB:CC:DD:EE:02","online":false}'
INFO = b'{"fw":"1.2.0","build":34,"mac":"aa:bb:cc:dd:ee:01"}'
