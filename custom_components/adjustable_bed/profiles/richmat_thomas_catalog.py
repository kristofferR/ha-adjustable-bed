"""Thomas legacy bindings grouped by their verified widget signature."""

from typing import Final

# Each memory widget names a recall opcode and, when present, its separate save.
MEMORY_ROWS: Final = (
    (
        "2i a7rm afrn bgrn blrn btrm eerm garm iirm ikrm inrm j8rm m7rm v3rm vjrm w1rm w4rm w9rm "
        "whrm wrrm ybrm ",
        (("M1", 0x2E, 0x2B),),
    ),
    (
        "3i ",
        (
            ("ZG", 0x45, 0x66),
            ("M1", 0x2E, 0x2B),
            ("M2", 0x2F, 0x2C),
            ("M3", 0x30, 0x2D),
            ("M4", 0xB2, 0xB3),
            ("M5", 0xF4, 0xF5),
            ("FACTORY_RESET", 0x62, None),
        ),
    ),
    (
        "3i_2 a1rm firm iqrm ",
        (
            ("ZG", 0x45, 0x66),
            ("M1", 0x2E, 0x2B),
            ("M2", 0x2F, 0x2C),
        ),
    ),
    (
        "4i 4i_2 5i 6i 7i 7irm ",
        (
            ("SNORE", 0x46, 0x69),
            ("ZG", 0x45, 0x66),
            ("TV", 0x58, 0x64),
            ("M1", 0x2E, 0x2B),
            ("M2", 0x2F, 0x2C),
            ("M3", 0x30, 0x2D),
            ("FACTORY_RESET", 0x62, None),
        ),
    ),
    (
        "4it ",
        (
            ("SNORE", 0x46, 0x69),
            ("ZG", 0x45, 0x66),
            ("TV", 0x58, 0x64),
            ("M1", 0x2E, 0x2B),
            ("M2", 0x2F, 0x2C),
            ("M3", 0x30, 0x2D),
            ("M4", 0xB2, 0xB3),
            ("M5", 0xF4, 0xF5),
            ("FACTORY_RESET", 0x62, None),
        ),
    ),
    (
        "6drm 6erm adrn cwrm e4rn l4rm ",
        (
            ("SNORE", 0x46, 0x69),
            ("ZG", 0x45, 0x66),
        ),
    ),
    (
        "6hrm ",
        (
            ("TV", 0x58, 0x64),
            ("ZG", 0x45, 0x66),
            ("LOUNGE", 0x59, 0x65),
            ("M1", 0x2E, 0x2B),
            ("M2", 0x2F, 0x2C),
            ("M3", 0x30, 0x2D),
            ("FACTORY_RESET", 0x62, None),
        ),
    ),
    (
        "a0rm ",
        (
            ("TV", 0x58, 0x64),
            ("SNORE", 0x46, 0x69),
            ("ZG", 0x45, 0x66),
            ("M1", 0x2E, 0x2B),
            ("M2", 0x2F, 0x2C),
            ("M3", 0x30, 0x2D),
        ),
    ),
    (
        "a2rm bmrm c5rn ilrm r6rm uhrm vxrm w7rm ",
        (
            ("M1", 0x2E, 0x2B),
            ("M2", 0x2F, 0x2C),
            ("M3", 0x30, 0x2D),
        ),
    ),
    (
        "a2rn cgrn ",
        (
            ("ZG", 0x45, 0x66),
            ("TV", 0x58, 0x64),
            ("SNORE", 0x46, 0x69),
            ("M1", 0x2E, 0x2B),
        ),
    ),
    (
        "a3rm bjrm bkrm blrm m3rm mmrm mrrm o2rm o9rm ozrm r2rm r5rm u1rm u2rm ufrm umrm uqrm "
        "v8rm vcrm w2rm w3rm w6rm wdrm wsrm zr12 ",
        (
            ("TV", 0x58, 0x64),
            ("ZG", 0x45, 0x66),
            ("LOUNGE", 0x59, 0x65),
            ("M1", 0x2E, 0x2B),
            ("M2", 0x2F, 0x2C),
        ),
    ),
    (
        "a3rn ",
        (
            ("ZG", 0x45, 0x66),
            ("LOUNGE", 0x59, 0x65),
            ("SNORE", 0x46, 0x69),
            ("TV", 0x58, 0x64),
            ("M1", 0x2E, 0x2B),
        ),
    ),
    (
        "a5rn aern crrn czrn d9rn ddrn dorn dtrn e1rn e2rn ggrm i7rm icrm ierm ihrm k5rm karm "
        "mprm mtrm o0rm oyrm t9rm u6rm uurm uyrm v1rm virm y7rm y9rm ",
        (
            ("ZG", 0x45, 0x66),
            ("SNORE", 0x46, 0x69),
            ("M1", 0x2E, 0x2B),
        ),
    ),
    (
        "a6rm a8rm b8rm b8tt b9rm bcrm fgrm fjrm llrm t4rm worm x2rm y2rm ycrm ",
        (("ZG", 0x45, 0x66),),
    ),
    (
        "a6rn b3rn b4rn b5rn bcrn bdrn bfrn ctrn dprn f0rm fsrm g8rm harm hvrm jmrm k4rm k6rm "
        "m8rm mvrm ",
        (
            ("ZG", 0x45, 0x66),
            ("SNORE", 0x46, 0x69),
            ("TV", 0x58, 0x64),
            ("M1", 0x2E, 0x2B),
        ),
    ),
    (
        "a7rn b9rn burn djrn dmrn efrm hbrm hqrm kdrm kjrm lfrm t3rm verm ",
        (
            ("ZG", 0x45, 0x66),
            ("SNORE", 0x46, 0x69),
            ("TV", 0x58, 0x64),
            ("M1", 0x2E, 0x2B),
            ("M2", 0x2F, 0x2C),
        ),
    ),
    (
        "a8rn dbrn ehrm i8rm i9rm ifrm j3rm jtrm ldrm lerm lgrm p6rm urrm ",
        (
            ("SNORE", 0x46, 0x69),
            ("M1", 0x2E, 0x2B),
        ),
    ),
    (
        "a9rm cerm d4rm elrm i1rm i2rm i3rm ksrm o4rm o7rm oarm p4rm p5rm t5rm tarm u5rm ugrm "
        "uorm uvrm uwrm v4rm v9rm vmrm wirm wnrm wurm wxrm yjrm ",
        (
            ("TV", 0x58, 0x64),
            ("ZG", 0x45, 0x66),
            ("SNORE", 0x46, 0x69),
            ("M1", 0x2E, 0x2B),
            ("M2", 0x2F, 0x2C),
        ),
    ),
    (
        "abrm b9tt l7rm m9rm ",
        (
            ("ZG", 0x45, 0x66),
            ("M1", 0x2E, 0x2B),
            ("FACTORY_RESET", 0x62, None),
        ),
    ),
    (
        "acrm ",
        (
            ("TV", 0x58, 0x64),
            ("LOUNGE", 0x59, 0x65),
            ("ZG", 0x45, 0x66),
            ("SNORE", 0x46, 0x69),
            ("FACTORY_RESET", 0x62, None),
        ),
    ),
    (
        "acrn n2rm u9rm zr21 ",
        (
            ("ZG", 0x45, 0x66),
            ("FACTORY_RESET", 0x62, None),
        ),
    ),
    (
        "adrm ",
        (
            ("TV", 0x58, 0x64),
            ("LOUNGE", 0x59, 0x65),
            ("ZG", 0x45, 0x66),
            ("SNORE", 0x46, 0x69),
            ("M1", 0x2E, 0x2B),
            ("M2", 0x2F, 0x2C),
            ("M3", 0x30, 0x2D),
            ("FACTORY_RESET", 0x62, None),
        ),
    ),
    (
        "aerm ",
        (
            ("HEAD_UP_FOOT_UP", 0x23, None),
            ("TV", 0x58, 0x64),
            ("ZG", 0x45, 0x66),
            ("SNORE", 0x46, 0x69),
            ("M1", 0x2E, 0x2B),
            ("M2", 0x2F, 0x2C),
            ("LUMBAR", 0x91, 0x92),
        ),
    ),
    (
        "afrm agrm ",
        (
            ("HEAD_UP_FOOT_UP", 0x23, None),
            ("TV", 0x58, 0x64),
            ("ZG", 0x45, 0x66),
            ("SNORE", 0x46, 0x69),
            ("M1", 0x2E, 0x2B),
            ("M2", 0x2F, 0x2C),
        ),
    ),
    (
        "ahrm p3rm wcrm ",
        (
            ("TV", 0x58, 0x64),
            ("ZG", 0x45, 0x66),
            ("SNORE", 0x46, 0x69),
        ),
    ),
    (
        "airm ajrm bkrn bmrn bzrn d0rm d1rm ghrm m6rm o8rm p2rm utrm vlrm vnrm wkrm xcrm y6rm ",
        (
            ("ZG", 0x45, 0x66),
            ("SNORE", 0x46, 0x69),
            ("M1", 0x2E, 0x2B),
            ("M2", 0x2F, 0x2C),
        ),
    ),
    (
        "airn ",
        (
            ("ZG", 0x45, 0x66),
            ("LOUNGE", 0x59, 0x65),
            ("SNORE", 0x46, 0x69),
            ("M1", 0x2E, 0x2B),
            ("M2", 0x2F, 0x2C),
        ),
    ),
    (
        "akrm c7rn cern csrn hyrm krrm sarm udrm vgrm x1rm yarm ydrm zr40 ",
        (
            ("ZG", 0x45, 0x66),
            ("SNORE", 0x46, 0x69),
        ),
    ),
    (
        "alrn awrn bprn d7rm e3rn i0rm i4rm mlrm otrm u7rm u8rm zri0 ",
        (
            ("ZG", 0x45, 0x66),
            ("SNORE", 0x46, 0x69),
            ("M1", 0x2E, 0x2B),
            ("FACTORY_RESET", 0x62, None),
        ),
    ),
    (
        "amrn h9rm ",
        (
            ("ZG", 0x45, 0x66),
            ("SNORE", 0x46, 0x69),
            ("TV", 0x58, 0x64),
            ("M1", 0x2E, 0x2B),
            ("M2", 0x2F, 0x2C),
            ("FACTORY_RESET", 0x62, None),
        ),
    ),
    (
        "anrn hsrm ",
        (
            ("ZG", 0x45, 0x66),
            ("TV", 0x58, 0x64),
            ("SNORE", 0x46, 0x69),
            ("M1", 0x2E, 0x2B),
            ("M2", 0x2F, 0x2C),
            ("M3", 0x30, 0x2D),
        ),
    ),
    (
        "arrn ",
        (
            ("ZG", 0x45, 0x66),
            ("TV", 0x58, 0x64),
            ("LOUNGE", 0x59, 0x65),
            ("SNORE", 0x46, 0x69),
            ("M1", 0x2E, 0x2B),
            ("M2", 0x2F, 0x2C),
        ),
    ),
    (
        "atrn dxrn dyrn dzrn klrm ",
        (
            ("ZG", 0x45, 0x66),
            ("SNORE", 0x46, 0x69),
            ("TV", 0x58, 0x64),
            ("LOUNGE", 0x59, 0x65),
            ("M1", 0x2E, 0x2B),
            ("M2", 0x2F, 0x2C),
            ("M3", 0x30, 0x2D),
        ),
    ),
    (
        "aurm awrm axrm e5rm jprm lkrm ",
        (
            ("TV", 0x58, 0x64),
            ("SNORE", 0x46, 0x69),
            ("ZG", 0x45, 0x66),
            ("M1", 0x2E, 0x2B),
            ("M2", 0x2F, 0x2C),
        ),
    ),
    (
        "aurn ",
        (
            ("ZG", 0x45, 0x66),
            ("TV", 0x58, 0x64),
            ("LOUNGE", 0x59, 0x65),
            ("SNORE", 0x46, 0x69),
            ("M1", 0x2E, 0x2B),
        ),
    ),
    (
        "azrn bern bnrn d2rn dern dnrn g9rm glrm gsrm h4rm hlrm hrrm mwrm mxrm myrm xirm ",
        (
            ("ZG", 0x45, 0x66),
            ("SNORE", 0x46, 0x69),
            ("TV", 0x58, 0x64),
            ("LOUNGE", 0x59, 0x65),
            ("M1", 0x2E, 0x2B),
        ),
    ),
    (
        "b1rn s9rm uarm ujrm v6rm varm zr90 ",
        (
            ("ZG", 0x45, 0x66),
            ("SNORE", 0x46, 0x69),
            ("FACTORY_RESET", 0x62, None),
        ),
    ),
    (
        "b4rm u3rm u4rm vvrm ",
        (
            ("TV", 0x58, 0x64),
            ("ZG", 0x45, 0x66),
            ("SNORE", 0x46, 0x69),
            ("LOUNGE", 0x59, 0x65),
            ("M1", 0x2E, 0x2B),
        ),
    ),
    (
        "b5rm vtrm vurm y3rm ",
        (
            ("TV", 0x58, 0x64),
            ("ZG", 0x45, 0x66),
        ),
    ),
    (
        "barn ",
        (
            ("ZG", 0x45, 0x66),
            ("SNORE", 0x46, 0x69),
            ("TV", 0x58, 0x64),
            ("YOGA", 0xF0, 0xF1),
            ("M1", 0x2E, 0x2B),
            ("M2", 0x2F, 0x2C),
            ("HEAD_UP_ONLY", 0x3D, None),
        ),
    ),
    (
        "bdrm igrm ucrm zra0 ",
        (
            ("TV", 0x58, 0x64),
            ("ZG", 0x45, 0x66),
            ("SNORE", 0x46, 0x69),
            ("LOUNGE", 0x59, 0x65),
        ),
    ),
    (
        "berm thrm uprm v2rm zr11 ",
        (
            ("TV", 0x58, 0x64),
            ("ZG", 0x45, 0x66),
            ("LOUNGE", 0x59, 0x65),
        ),
    ),
    (
        "bfrm bgrm bhrm birm ",
        (
            ("TV", 0x58, 0x64),
            ("ZG", 0x45, 0x66),
            ("LOUNGE", 0x59, 0x65),
            ("SNORE", 0x46, 0x69),
        ),
    ),
    (
        "bhrn brrn d3rn dkrn vfrm ",
        (
            ("ZG", 0x45, 0x66),
            ("TV", 0x58, 0x64),
            ("M1", 0x2E, 0x2B),
        ),
    ),
    (
        "birn ",
        (
            ("ZG", 0x45, 0x66),
            ("TV", 0x58, 0x64),
            ("SNORE", 0x46, 0x69),
            ("LOUNGE", 0x59, 0x65),
            ("M1", 0x2E, 0x2B),
            ("M2", 0x2F, 0x2C),
            ("M3", 0x30, 0x2D),
        ),
    ),
    (
        "bnrm oqrm ",
        (
            ("TV", 0x58, 0x64),
            ("ZG", 0x45, 0x66),
            ("SNORE", 0x46, 0x69),
            ("M1", 0x2E, 0x2B),
            ("M2", 0x2F, 0x2C),
            ("M3", 0x30, 0x2D),
        ),
    ),
    (
        "born hxrm kgrm ",
        (("SNORE", 0x46, 0x69),),
    ),
    (
        "bprm i6rm t1rm t6rm t8rm vprm y5rm zr80 ",
        (
            ("M1", 0x2E, 0x2B),
            ("M2", 0x2F, 0x2C),
        ),
    ),
    (
        "bsrn ",
        (
            ("ZG", 0x45, 0x66),
            ("TV", 0x58, 0x64),
            ("M1", 0x2E, 0x2B),
            ("M2", 0x2F, 0x2C),
        ),
    ),
    (
        "bzrm ",
        (
            ("TV", 0x58, 0x64),
            ("ZG", 0x45, 0x66),
            ("LOUNGE", 0x59, 0x65),
            ("M1", 0x2E, 0x2B),
            ("M2", 0x2F, 0x2C),
            ("M3", 0x30, 0x2D),
            ("RELAX", 0x70, None),
        ),
    ),
    (
        "c3rn c4rn c6rn mbrm n3rm ",
        (
            ("ZG", 0x45, 0x66),
            ("SNORE", 0x46, 0x69),
            ("TV", 0x58, 0x64),
            ("LOUNGE", 0x59, 0x65),
            ("M1", 0x2E, 0x2B),
            ("M2", 0x2F, 0x2C),
            ("FACTORY_RESET", 0x62, None),
        ),
    ),
    (
        "c8rn cirn cnrn d1rn darn ",
        (
            ("ZG", 0x45, 0x66),
            ("SNORE", 0x46, 0x69),
            ("TV", 0x58, 0x64),
            ("LOUNGE", 0x59, 0x65),
            ("M1", 0x2E, 0x2B),
            ("M2", 0x2F, 0x2C),
        ),
    ),
    (
        "cfrm fmrm fnrm ftrm gkrm jxrm ",
        (
            ("SNORE", 0x46, 0x69),
            ("ZG", 0x45, 0x66),
            ("M1", 0x2E, 0x2B),
        ),
    ),
    (
        "cjrn cxrn ",
        (
            ("ZG", 0x45, 0x66),
            ("SNORE", 0x46, 0x69),
            ("TV", 0x58, 0x64),
            ("M1", 0x2E, 0x2B),
            ("M2", 0x2F, 0x2C),
            ("M3", 0x30, 0x2D),
        ),
    ),
    (
        "curn v7rm ",
        (
            ("ZG", 0x45, 0x66),
            ("SNORE", 0x46, 0x69),
            ("M1", 0x2E, 0x2B),
            ("M2", 0x2F, 0x2C),
            ("M3", 0x30, 0x2D),
            ("FACTORY_RESET", 0x62, None),
        ),
    ),
    (
        "cwrn ",
        (
            ("ZG", 0x45, 0x66),
            ("SNORE", 0x46, 0x69),
            ("TV", 0x58, 0x64),
            ("M1", 0x2E, 0x2B),
            ("M2", 0x2F, 0x2C),
            ("M3", 0x30, 0x2D),
            ("FACTORY_RESET", 0x62, None),
        ),
    ),
    (
        "cxrm ",
        (
            ("ZG", 0x45, 0x66),
            ("SNORE", 0x46, 0x69),
            ("TV", 0x58, 0x64),
            ("M2", 0x2F, 0x2C),
            ("M1", 0x2E, 0x2B),
        ),
    ),
    (
        "cyrm t7rm ",
        (
            ("ZG", 0x45, 0x66),
            ("TV", 0x58, 0x64),
            ("SNORE", 0x46, 0x69),
            ("M1", 0x2E, 0x2B),
            ("M2", 0x2F, 0x2C),
        ),
    ),
    (
        "cyrn dqrn jkrm ukrm ulrm zra2 ",
        (
            ("ZG", 0x45, 0x66),
            ("SNORE", 0x46, 0x69),
            ("M1", 0x2E, 0x2B),
            ("M2", 0x2F, 0x2C),
            ("M3", 0x30, 0x2D),
        ),
    ),
    (
        "d2rm iarm isrm p0rm vdrm vorm ",
        (
            ("TV", 0x58, 0x64),
            ("ZG", 0x45, 0x66),
            ("M1", 0x2E, 0x2B),
            ("M2", 0x2F, 0x2C),
        ),
    ),
    (
        "dfrm ",
        (
            ("TV", 0x58, 0x64),
            ("SNORE", 0x46, 0x69),
            ("ZG", 0x45, 0x66),
            ("M3", 0x30, 0x2D),
            ("M1", 0x2E, 0x2B),
        ),
    ),
    (
        "dgrm ",
        (
            ("SNORE", 0x46, 0x69),
            ("M3", 0x30, 0x2D),
            ("ZG", 0x45, 0x66),
        ),
    ),
    (
        "dirm ",
        (
            ("TV", 0x58, 0x64),
            ("SNORE", 0x46, 0x69),
            ("ZG", 0x45, 0x66),
            ("M1", 0x2E, 0x2B),
            ("M2", 0x2F, 0x2C),
            ("FACTORY_RESET", 0x62, None),
        ),
    ),
    (
        "dirn dlrn dvrn frrm l5rm vqrm y0rm ykrm zr60 ",
        (
            ("ZG", 0x45, 0x66),
            ("M1", 0x2E, 0x2B),
        ),
    ),
    (
        "dnrm ",
        (
            ("M1", 0x2E, 0x2B),
            ("M2", 0x2F, 0x2C),
            ("TV", 0x58, 0x64),
            ("ZG", 0x45, 0x66),
            ("YOGA", 0xF0, 0xF1),
            ("SNORE", 0x46, 0x69),
        ),
    ),
    (
        "drrn lbrm ",
        (
            ("ZG", 0x45, 0x66),
            ("SNORE", 0x46, 0x69),
            ("TV", 0x58, 0x64),
        ),
    ),
    (
        "dtrm e6rm eorm farm fbrm jcrm kprm xtrm ",
        (
            ("SNORE", 0x46, 0x69),
            ("ZG", 0x45, 0x66),
            ("M1", 0x2E, 0x2B),
            ("M2", 0x2F, 0x2C),
        ),
    ),
    (
        "durn ",
        (
            ("ZG", 0x45, 0x66),
            ("TV", 0x58, 0x64),
            ("LOUNGE", 0x59, 0x65),
            ("M1", 0x2E, 0x2B),
        ),
    ),
    (
        "dzrm ",
        (
            ("ZG", 0x45, 0x66),
            ("SNORE", 0x46, 0x69),
            ("TV", 0x58, 0x64),
            ("YOGA", 0xF0, 0xF1),
            ("M1", 0x2E, 0x2B),
        ),
    ),
    (
        "e1rm ",
        (
            ("SNORE", 0x46, 0x69),
            ("ZG", 0x45, 0x66),
            ("TV", 0x58, 0x64),
            ("M1", 0x2E, 0x2B),
        ),
    ),
    (
        "earm ",
        (
            ("ZG", 0x45, 0x66),
            ("SNORE", 0x46, 0x69),
            ("TV", 0x58, 0x64),
            ("YOGA", 0x58, 0xF1),
            ("M1", 0x2E, 0x2B),
            ("M2", 0x2F, 0x2C),
        ),
    ),
    (
        "ebrm ",
        (
            ("ZG", 0x45, 0x66),
            ("SNORE", 0x46, 0x69),
            ("TV", 0x58, 0x64),
            ("YOGA", 0xF0, 0xF1),
            ("M1", 0x2E, 0x2B),
            ("M2", 0x2F, 0x2C),
        ),
    ),
    (
        "esrm xzrm ",
        (
            ("ZG", 0x45, 0x66),
            ("LOUNGE", 0x59, 0x65),
            ("TV", 0x58, 0x64),
            ("M1", 0x2E, 0x2B),
            ("M2", 0x2F, 0x2C),
        ),
    ),
    (
        "fhrm ",
        (
            ("TV", 0x58, 0x64),
            ("LOUNGE", 0x59, 0x65),
            ("SNORE", 0x46, 0x69),
            ("ZG", 0x45, 0x66),
            ("M1", 0x2E, 0x2B),
        ),
    ),
    (
        "gorm ",
        (
            ("ZG", 0x45, 0x66),
            ("M1", 0x2E, 0x2B),
            ("M2", 0x2F, 0x2C),
            ("FACTORY_RESET", 0x62, None),
        ),
    ),
    (
        "gqrm ",
        (
            ("SNORE", 0x46, 0x69),
            ("ZG", 0x45, 0x66),
            ("M1", 0x2E, 0x2B),
            ("FACTORY_RESET", 0x62, None),
        ),
    ),
    (
        "h2rm ",
        (
            ("TV", 0x58, 0x64),
            ("SNORE", 0x46, 0x69),
            ("M5", 0xF4, 0xF5),
        ),
    ),
    (
        "hnrm ",
        (
            ("ZG", 0x45, 0x66),
            ("SNORE", 0x46, 0x69),
            ("TV", 0x58, 0x64),
            ("M5", 0xF4, 0xF5),
            ("YOGA", 0xF0, 0xF1),
        ),
    ),
    (
        "i5rm ",
        (
            ("ZG", 0x45, 0x66),
            ("SNORE", 0x46, 0x69),
            ("M1", 0x2E, 0x2B),
            ("M2", 0x2F, 0x2C),
            ("FACTORY_RESET", 0x62, None),
        ),
    ),
    (
        "ibrm l6rm vhrm vsrm wjrm wvrm wwrm wyrm ",
        (
            ("TV", 0x58, 0x64),
            ("ZG", 0x45, 0x66),
            ("SNORE", 0x46, 0x69),
            ("M1", 0x2E, 0x2B),
        ),
    ),
    (
        "idrm iorm zr10 ",
        (
            ("TV", 0x58, 0x64),
            ("ZG", 0x45, 0x66),
            ("M1", 0x2E, 0x2B),
        ),
    ),
    (
        "irrm tbrm uirm vbrm y8rm z8rm zr50 zr51 ",
        (
            ("TV", 0x58, 0x64),
            ("ZG", 0x45, 0x66),
            ("SNORE", 0x46, 0x69),
            ("LOUNGE", 0x59, 0x65),
            ("M1", 0x2E, 0x2B),
            ("M2", 0x2F, 0x2C),
        ),
    ),
    (
        "j2rm j7rm jyrm ",
        (
            ("SNORE", 0x46, 0x69),
            ("ZG", 0x45, 0x66),
            ("TV", 0x58, 0x64),
            ("LOUNGE", 0x59, 0x65),
            ("M1", 0x2E, 0x2B),
            ("M2", 0x2F, 0x2C),
        ),
    ),
    (
        "jurm ",
        (
            ("ZG", 0x45, 0x66),
            ("SNORE", 0x46, 0x69),
            ("LOUNGE", 0x59, 0x65),
        ),
    ),
    (
        "jwrm ",
        (
            ("TV", 0x58, 0x64),
            ("SNORE", 0x46, 0x69),
            ("ZG", 0x45, 0x66),
            ("M1", 0x2E, 0x2B),
        ),
    ),
    (
        "k3rm ",
        (
            ("ZG", 0x45, 0x66),
            ("SNORE", 0x46, 0x69),
            ("TV", 0x58, 0x64),
            ("M5", 0xF4, 0xF5),
            ("YOGA", 0xF0, 0xF1),
            ("FACTORY_RESET", 0x62, None),
        ),
    ),
    (
        "khrm kurm lhrm ",
        (
            ("ZG", 0x45, 0x66),
            ("SNORE", 0x46, 0x69),
            ("TV", 0x58, 0x64),
            ("LOUNGE", 0x59, 0x65),
        ),
    ),
    (
        "kwrm ",
        (
            ("TV", 0x58, 0x64),
            ("LOUNGE", 0x59, 0x65),
            ("ZG", 0x45, 0x66),
            ("M1", 0x2E, 0x2B),
            ("M2", 0x2F, 0x2C),
        ),
    ),
    (
        "larm ",
        (
            ("ZG", 0x45, 0x66),
            ("LOUNGE", 0x59, 0x65),
            ("FACTORY_RESET", 0x62, None),
        ),
    ),
    (
        "lprm ",
        (
            ("ZG", 0x45, 0x66),
            ("TV", 0x58, 0x64),
            ("LOUNGE", 0x59, 0x65),
            ("M1", 0x2E, 0x2B),
            ("M2", 0x2F, 0x2C),
        ),
    ),
    (
        "m2rm ",
        (
            ("LOUNGE", 0x59, 0x65),
            ("SNORE", 0x46, 0x69),
            ("M1", 0x2E, 0x2B),
            ("M2", 0x2F, 0x2C),
        ),
    ),
    (
        "m5rm o3rm osrm oxrm uerm ",
        (
            ("TV", 0x58, 0x64),
            ("ZG", 0x45, 0x66),
            ("LOUNGE", 0x59, 0x65),
            ("M1", 0x2E, 0x2B),
            ("M2", 0x2F, 0x2C),
            ("M3", 0x30, 0x2D),
        ),
    ),
    (
        "mqrm xgrm xlrm ",
        (
            ("ZG", 0x45, 0x66),
            ("SNORE", 0x46, 0x69),
            ("M1", 0x2E, 0x2B),
            ("HEAD_UP_ONLY", 0x3D, None),
        ),
    ),
    (
        "msrm ",
        (
            ("ZG", 0x45, 0x66),
            ("SNORE", 0x46, 0x69),
            ("TV", 0x58, 0x64),
            ("M1", 0x2E, 0x2B),
            ("M2", 0x2F, 0x2C),
            ("HEAD_UP_ONLY", 0x3D, None),
        ),
    ),
    (
        "murm ",
        (
            ("ZG", 0x45, 0x66),
            ("SNORE", 0x46, 0x69),
            ("TV", 0x58, 0x64),
            ("LOUNGE", 0x59, 0x65),
            ("M1", 0x2E, 0x2B),
            ("M2", 0x2F, 0x2C),
            ("HEAD_UP_ONLY", 0x3D, None),
        ),
    ),
    (
        "n4rm n5rm ",
        (
            ("ZG", 0x45, 0x66),
            ("SNORE", 0x46, 0x69),
            ("TV", 0x58, 0x64),
            ("LOUNGE", 0x59, 0x65),
            ("FACTORY_RESET", 0x62, None),
        ),
    ),
    (
        "o1rm unrm vkrm yhrm ",
        (
            ("TV", 0x58, 0x64),
            ("ZG", 0x45, 0x66),
            ("SNORE", 0x46, 0x69),
            ("M1", 0x2E, 0x2B),
            ("M2", 0x2F, 0x2C),
            ("FACTORY_RESET", 0x62, None),
        ),
    ),
    (
        "o5rm o6rm omrm onrm vyrm w0rm warm wbrm wtrm ",
        (
            ("TV", 0x58, 0x64),
            ("ZG", 0x45, 0x66),
            ("LOUNGE", 0x59, 0x65),
            ("M1", 0x2E, 0x2B),
        ),
    ),
    (
        "oorm ",
        (
            ("HEAD_UP_FOOT_DOWN", 0x21, None),
            ("ZG", 0x45, 0x66),
            ("LOUNGE", 0x59, 0x65),
            ("M1", 0x2E, 0x2B),
        ),
    ),
    (
        "orrm vzrm ",
        (("TV", 0x58, 0x64),),
    ),
    (
        "ourm ",
        (
            ("HEAD_UP_FOOT_DOWN", 0x21, None),
            ("HEAD_DOWN_FOOT_UP", 0x22, None),
        ),
    ),
    (
        "owrm ",
        (
            ("HEAD_UP_ONLY", 0x3D, None),
            ("FOOT_UP_ONLY", 0x3E, None),
            ("HEAD_UP_FOOT_DOWN", 0x21, None),
            ("HEAD_DOWN_FOOT_UP", 0x22, None),
        ),
    ),
    (
        "p1rm ",
        (
            ("TV", 0x58, 0x64),
            ("ZG", 0x45, 0x66),
            ("LOUNGE", 0x59, 0x65),
            ("SNORE", 0x46, 0x69),
            ("M1", 0x2E, 0x2B),
            ("M2", 0x2F, 0x2C),
        ),
    ),
    (
        "p9rm ",
        (
            ("SNORE", 0x46, 0x69),
            ("M1", 0x2E, 0x2B),
            ("M2", 0x2F, 0x2C),
        ),
    ),
    (
        "u0rm ",
        (
            ("ZG", 0x45, 0x66),
            ("LOUNGE", 0x59, 0x65),
            ("M1", 0x2E, 0x2B),
            ("M2", 0x2F, 0x2C),
            ("M3", 0x30, 0x2D),
            ("FACTORY_RESET", 0x62, None),
        ),
    ),
    (
        "uxrm werm ",
        (
            ("ZG", 0x45, 0x66),
            ("SNORE", 0x46, 0x69),
            ("LOUNGE", 0x59, 0x65),
            ("M1", 0x2E, 0x2B),
            ("M2", 0x2F, 0x2C),
        ),
    ),
    (
        "uzrm ",
        (
            ("ZG", 0x45, 0x66),
            ("LOUNGE", 0x59, 0x65),
            ("M1", 0x2E, 0x2B),
            ("M2", 0x2F, 0x2C),
            ("M3", 0x30, 0x2D),
            ("TV", 0x58, 0x64),
            ("FACTORY_RESET", 0x62, None),
        ),
    ),
    (
        "v0rm ",
        (
            ("TV", 0x58, 0x64),
            ("ZG", 0x45, 0x66),
            ("LOUNGE", 0x59, 0x65),
            ("FACTORY_RESET", 0x62, None),
        ),
    ),
    (
        "vrrm ",
        (
            ("M2", 0x2F, 0x2C),
            ("FLAT2", 0x6C, None),
        ),
    ),
    (
        "vwrm ",
        (
            ("TV", 0x58, 0x64),
            ("ZG", 0x45, 0x66),
            ("SNORE", 0x46, 0x69),
            ("LOUNGE", 0x59, 0x65),
            ("M1", 0x2E, 0x2B),
            ("M2", 0x2F, 0x2C),
            ("M3", 0x30, 0x2D),
        ),
    ),
    (
        "w5rm ",
        (
            ("ZG", 0x45, 0x66),
            ("M1", 0x2E, 0x2B),
            ("M2", 0x2F, 0x2C),
            ("M3", 0x30, 0x2D),
        ),
    ),
    (
        "wlrm y4rm ",
        (
            ("TV", 0x58, 0x64),
            ("ZG", 0x45, 0x66),
            ("SNORE", 0x46, 0x69),
            ("LOUNGE", 0x59, 0x65),
            ("M2", 0x2F, 0x2C),
            ("M3", 0x30, 0x2D),
        ),
    ),
    (
        "wprm ",
        (
            ("TV", 0x58, 0x64),
            ("M1", 0x2E, 0x2B),
            ("M2", 0x2F, 0x2C),
        ),
    ),
    (
        "wqrm ",
        (
            ("ZG", 0x45, 0x66),
            ("LOUNGE", 0x59, 0x65),
            ("M1", 0x2E, 0x2B),
        ),
    ),
    (
        "xfrm ",
        (
            ("TV", 0x58, 0x64),
            ("ZG", 0x45, 0x66),
            ("SNORE", 0x46, 0x69),
            ("M1", 0x2E, 0x2B),
            ("M2", 0x2F, 0x2C),
            ("HEAD_UP_ONLY", 0x3D, None),
        ),
    ),
    (
        "y1rm ",
        (
            ("HEAD_UP_FOOT_UP", 0x23, None),
            ("ZG", 0x45, 0x66),
            ("SNORE", 0x46, 0x69),
            ("M1", 0x2E, 0x2B),
        ),
    ),
    (
        "yerm ",
        (
            ("TV", 0x58, 0x64),
            ("ZG", 0x45, 0x66),
            ("SNORE", 0x46, 0x69),
            ("LOUNGE", 0x59, 0x65),
            ("M1", 0x2E, 0x2B),
            ("M2", 0x2F, 0x2C),
            ("FACTORY_RESET", 0x62, None),
        ),
    ),
    (
        "yfrm ",
        (
            ("HEAD_UP_FOOT_DOWN", 0x21, None),
            ("HEAD_DOWN_FOOT_UP", 0x22, None),
            ("M1", 0x2E, 0x2B),
            ("M2", 0x2F, 0x2C),
        ),
    ),
    (
        "ygrm ",
        (
            ("HEAD_UP_FOOT_DOWN", 0x21, None),
            ("HEAD_DOWN_FOOT_UP", 0x22, None),
            ("HEAD_UP_FOOT_UP", 0x23, None),
            ("TV", 0x58, 0x64),
            ("ZG", 0x45, 0x66),
            ("SNORE", 0x46, 0x69),
            ("M1", 0x2E, 0x2B),
            ("M2", 0x2F, 0x2C),
        ),
    ),
    (
        "yirm yorm ",
        (
            ("HEAD_UP_ONLY", 0x3D, None),
            ("TV", 0x58, 0x64),
            ("ZG", 0x45, 0x66),
            ("SNORE", 0x46, 0x69),
            ("LOUNGE", 0x59, 0x65),
            ("M1", 0x2E, 0x2B),
        ),
    ),
    (
        "ymrm ",
        (
            ("HEAD_UP_ONLY", 0x3D, None),
            ("TV", 0x58, 0x64),
            ("ZG", 0x45, 0x66),
            ("LOUNGE", 0x59, 0x65),
            ("M1", 0x2E, 0x2B),
            ("M2", 0x2F, 0x2C),
        ),
    ),
    (
        "ynrm ",
        (
            ("HEAD_UP_ONLY", 0x3D, None),
            ("ZG", 0x45, 0x66),
            ("M1", 0x2E, 0x2B),
        ),
    ),
    (
        "yprm ",
        (
            ("HEAD_UP_ONLY", 0x3D, None),
            ("TV", 0x58, 0x64),
            ("ZG", 0x45, 0x66),
            ("LOUNGE", 0x59, 0x65),
            ("SNORE", 0x46, 0x69),
            ("M1", 0x2E, 0x2B),
            ("M2", 0x2F, 0x2C),
            ("M3", 0x30, 0x2D),
        ),
    ),
    (
        "zqrm ",
        (
            ("M3", 0x30, 0x2D),
            ("M4", 0xB2, 0xB3),
        ),
    ),
)

# Final opcodes of the resources selected by the Thomas massage adapter.
MASSAGE_ROWS: Final = (
    (
        "4i 4i_2 4it 5i 6i 7i 7irm a2rn a5rn a6rn a8rn adrn aern afrm afrn amrn anrn arrn b3rn "
        "b4rn b5rn bdrn bfrn bhrn birn bkrn bmrn bnrn born bsrn burn bzrn c3rn c4rn c6rn c7rn "
        "c8rn cern cfrm cgrn cjrn cnrn crrn csrn curn cwrm cyrn czrn d0rm d1rn d2rn d3rn darn "
        "dbrn ddrn dern dfrm djrn dlrn dmrn dnrn dqrn dtrm dtrn durn dyrn dzrn e1rm e2rn earm "
        "ebrm eerm ehrm eorm f0rm farm fgrm fhrm fmrm fnrm ftrm g9rm garm ggrm ghrm gkrm glrm "
        "gqrm gsrm hqrm hrrm hwrm hxrm hyrm i1rm j7rm jcrm jkrm jtrm jxrm k5rm k6rm kdrm kgrm "
        "klrm kprm krrm kwrm ldrm lerm lgrm lhrm lkrm lprm ltrm m2rm m8rm mprm mwrm mxrm myrm "
        "n3rm n4rm n5rm o8rm p1rm t7rm u4rm u5rm ufrm urrm uyrm vfrm vsrm w9rm wkrm wlrm wnrm "
        "wxrm xcrm xfrm xirm xlrm xtrm xzrm y4rm y6rm y8rm yirm ymrm yorm yprm zqrm zr50 zr51 ",
        (
            0x4C,
            0x4E,
            0x48,
            0x5F,
            0x63,
            0x61,
            0x5E,
        ),
    ),
    (
        "a0rm a1rm aarm ctrn cxrn efrm igrm l7rm lfrm m6rm m7rm marm p6rm vbrm vkrm vlrm vprm "
        "vurm vvrm vwrm vxrm vzrm w6rm w7rm whrm wjrm ",
        (
            0x4C,
            0x4E,
            0x48,
            0x5E,
        ),
    ),
    (
        "a2rm thrm ",
        (
            0x4C,
            0x4E,
            0x36,
            0x37,
            0x38,
            0x39,
            0x3A,
        ),
    ),
    (
        "6hrm a3rm a7rn a9rm agrm airn aurm awrm axrm b4rm bdrm bzrm cyrm d2rm d4rm dirm e5rm "
        "esrm firm frrm h2rm harm hbrm hnrm hvrm iarm ibrm isrm jmrm jprm jwrm ksrm m3rm mmrm "
        "mrrm o1rm o2rm o3rm o7rm o9rm oarm oqrm orrm osrm oxrm ozrm p0rm p4rm r5rm t5rm t9rm "
        "tarm u1rm u2rm u3rm uerm ugrm uhrm ukrm ulrm unrm utrm uvrm uzrm v0rm v2rm v4rm v8rm "
        "vcrm vdrm vorm vrrm vyrm w0rm w2rm w3rm warm wbrm wcrm wsrm yarm yhrm yjrm z8rm ",
        (
            0x4C,
            0x4E,
            0x48,
            0x5F,
            0x63,
            0x61,
        ),
    ),
    (
        "acrm adrm d7rm w5rm ",
        (
            0x4C,
            0x4E,
            0x4D,
            0x4F,
            0x48,
        ),
    ),
    (
        "ahrm i2rm i7rm i8rm icrm ihrm irrm mvrm v9rm virm vnrm wirm ",
        (
            0x4C,
            0x4E,
            0x48,
            0x5D,
        ),
    ),
    (
        "airm ajrm alrn l5rm tbrm ",
        (
            0x4C,
            0x4E,
            0x48,
        ),
    ),
    (
        "berm ",
        (
            0x4C,
            0x4E,
            0x4D,
            0x4F,
            0x48,
            0x5F,
            0x63,
            0x61,
        ),
    ),
    (
        "bprn e3rn ",
        (
            0x4C,
            0x4E,
            0x4D,
            0x4F,
            0x48,
            0x5E,
        ),
    ),
    (
        "cwrn d1rm ",
        (
            0x4C,
            0x4E,
            0x5E,
        ),
    ),
    (
        "gorm ",
        (
            0x4C,
            0x4E,
            0x4D,
            0x4F,
            0x48,
            0x5F,
            0x63,
            0x61,
            0x5E,
        ),
    ),
    (
        "hlrm mbrm p5rm yerm ",
        (
            0x4C,
            0x4E,
            0x48,
            0x5F,
            0x63,
            0x61,
            0x47,
        ),
    ),
    (
        "hsrm ",
        (
            0x4C,
            0x4E,
            0x48,
            0x5F,
            0x63,
            0x61,
            0x5E,
            0xA1,
            0xA2,
            0x9D,
            0x9E,
            0x9F,
            0x9C,
        ),
    ),
    (
        "i0rm i4rm ",
        (
            0x4C,
            0x4E,
            0x4D,
            0x4F,
            0x48,
            0x38,
            0x39,
            0x3A,
            0x47,
        ),
    ),
    (
        "i5rm u9rm v7rm ",
        (
            0x4C,
            0x4E,
            0x4D,
            0x4F,
            0x38,
            0x39,
            0x3A,
            0x47,
        ),
    ),
    (
        "ierm ",
        (
            0x4C,
            0x4E,
            0x48,
            0x5D,
            0x5E,
        ),
    ),
    (
        "iirm ",
        (
            0x4C,
            0x4E,
            0x5D,
        ),
    ),
    (
        "iorm ",
        (
            0x4C,
            0x4E,
            0x5F,
            0x63,
            0x61,
        ),
    ),
    (
        "j2rm j3rm jyrm ",
        (
            0x4C,
            0x4E,
            0x48,
            0x39,
            0x5F,
            0x63,
            0x61,
            0x5E,
        ),
    ),
    (
        "mlrm o0rm otrm oyrm uarm ujrm ",
        (
            0x4C,
            0x4E,
            0x4D,
            0x4F,
            0x38,
            0x39,
            0x3A,
            0x5F,
            0x63,
            0x61,
            0x47,
        ),
    ),
    (
        "b9rn drrn fjrm n2rm x2rm y2rm ",
        (
            0x4C,
            0x4E,
        ),
    ),
    (
        "o4rm ",
        (
            0x4C,
            0x4E,
            0x4D,
            0x4F,
            0x36,
            0x37,
            0x48,
            0x47,
        ),
    ),
    (
        "onrm ",
        (
            0x4C,
            0x4E,
            0x36,
            0x37,
            0x38,
            0x39,
            0x3A,
            0x5F,
            0x63,
            0x61,
        ),
    ),
    (
        "r2rm ",
        (
            0x4C,
            0x4E,
            0x4D,
            0x4F,
            0x5F,
            0x63,
            0x61,
            0x67,
            0xAF,
            0x68,
        ),
    ),
    (
        "v6rm ",
        (
            0x4C,
            0x4E,
            0x47,
        ),
    ),
    (
        "verm ",
        (
            0x4C,
            0x4E,
            0x48,
            0x61,
        ),
    ),
    (
        "vqrm ",
        (
            0x4C,
            0x4E,
            0x4D,
            0x4F,
        ),
    ),
    (
        "vtrm ",
        (
            0x4C,
            0x4E,
            0x5F,
            0x63,
            0x61,
            0x5E,
        ),
    ),
    (
        "y3rm ",
        (
            0x4C,
            0x4E,
            0x4D,
            0x4F,
            0x5F,
            0x63,
            0x61,
        ),
    ),
    (
        "ygrm ",
        (
            0x4C,
            0x4E,
            0x4D,
            0x4F,
            0x48,
            0x5F,
            0x63,
            0x61,
            0x5D,
            0x47,
        ),
    ),
    (
        "zri0 ",
        (
            0x4C,
            0x4E,
            0x38,
            0x39,
            0x3A,
            0x5F,
            0x63,
            0x61,
            0x47,
        ),
    ),
    (
        "b8tt ",
        (
            0x4D,
            0x4F,
        ),
    ),
    (
        "b9tt ",
        (
            0x4D,
            0x4F,
            0x5D,
            0x47,
        ),
    ),
    (
        "barn msrm ",
        (
            0x4D,
            0x4F,
            0x48,
            0x5F,
            0x63,
            0x61,
            0x5E,
        ),
    ),
    (
        "larm ",
        (
            0x4D,
            0x4F,
            0x48,
            0x5E,
        ),
    ),
    (
        "murm ",
        (
            0x4D,
            0x4F,
            0x5F,
            0x63,
            0x61,
            0x5E,
            0x32,
            0x33,
        ),
    ),
    (
        "wurm ",
        (
            0x4D,
            0x4F,
            0x48,
            0x5F,
            0x63,
            0x61,
        ),
    ),
    (
        "o6rm omrm oorm r6rm ",
        (
            0x4C,
            0x4E,
            0x36,
            0x37,
            0x38,
            0x39,
            0x3A,
            0x32,
            0x33,
        ),
    ),
    (
        "wdrm werm ",
        (
            0x4C,
            0x4E,
            0x48,
            0x5F,
            0x63,
            0x61,
            0x32,
            0x33,
        ),
    ),
    (
        "b8rm ",
        (
            0x48,
            0x39,
        ),
    ),
    (
        "bgrm ",
        (
            0x48,
            0x5F,
            0x63,
            0x61,
            0x5E,
        ),
    ),
    (
        "bhrm birm ",
        (
            0x48,
            0x5F,
            0x63,
            0x61,
            0x47,
        ),
    ),
    (
        "blrm bnrm ",
        (
            0x48,
            0x5F,
            0x63,
            0x61,
        ),
    ),
    (
        "o5rm ",
        (
            0x48,
            0x5F,
            0x63,
            0x61,
            0x5D,
        ),
    ),
    (
        "aerm ",
        (
            0x5F,
            0x63,
            0x61,
            0x5E,
        ),
    ),
    (
        "ilrm ",
        (
            0x5F,
            0x63,
            0x61,
        ),
    ),
    (
        "b1rm ",
        (
            0x67,
            0xAF,
            0x68,
            0x32,
            0x33,
        ),
    ),
    (
        "ifrm t3rm ",
        (0x5D,),
    ),
    (
        "i9rm inrm vgrm ",
        (
            0x32,
            0x33,
        ),
    ),
    (
        "ourm owrm ",
        (0x47,),
    ),
)

CALENDAR_ROWS: Final = (
    (
        "amrn ",
        (
            0x45,
            0x46,
            0x58,
            0x2E,
            0x2F,
            0xBF,
        ),
    ),
    (
        "b1rn c7rn cern csrn ",
        (
            0x45,
            0x46,
        ),
    ),
    (
        "bzrn ",
        (
            0x45,
            0x46,
            0x2E,
            0x2F,
        ),
    ),
    (
        "c3rn c4rn c6rn n3rm n4rm n5rm ",
        (
            0x45,
            0x46,
            0x58,
            0x59,
            0x2E,
            0x2F,
            0x5D,
            0xBF,
        ),
    ),
    (
        "c8rn cnrn ",
        (
            0x45,
            0x46,
            0x58,
            0x59,
            0x2E,
            0x2F,
        ),
    ),
    (
        "cjrn cxrn ",
        (
            0x45,
            0x46,
            0x58,
            0x2E,
            0x2F,
            0x30,
        ),
    ),
    (
        "crrn czrn ddrn dorn dtrn e2rn ",
        (
            0x45,
            0x46,
            0x2E,
        ),
    ),
    (
        "curn cyrn dqrn ",
        (
            0x45,
            0x46,
            0x2E,
            0x2F,
            0x30,
        ),
    ),
    (
        "d2rn dern dnrn ",
        (
            0x45,
            0x46,
            0x58,
            0x59,
            0x2E,
        ),
    ),
    (
        "dbrn ",
        (
            0x46,
            0x2E,
        ),
    ),
    (
        "drrn ",
        (
            0x45,
            0x46,
            0x58,
            0xF2,
        ),
    ),
    (
        "dvrn ",
        (
            0x45,
            0x2E,
        ),
    ),
    (
        "dxrn dyrn dzrn ",
        (
            0x45,
            0x46,
            0x58,
            0x59,
            0x2E,
            0x2F,
            0x30,
        ),
    ),
    (
        "kjrm ",
        (
            0x45,
            0x46,
            0x58,
            0x2E,
            0x2F,
        ),
    ),
    (
        "n2rm ",
        (
            0x45,
            0x5D,
            0xBF,
        ),
    ),
)
