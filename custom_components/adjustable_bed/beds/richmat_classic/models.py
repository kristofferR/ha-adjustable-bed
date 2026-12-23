"""Exact package-local selectable layouts; no hardware compatibility claim.

Data extracted outside this repository from the apps' catalogs in
``beds/richmat_classic/data``; not edited by hand.
"""

from ...profiles import (
    axisdrive,
    baseremote,
    dreamlab,
    homezone,
    innova_control,
    maxprime,
    tss_remote,
)
from ...profiles.bedsmart import ALIASES as BEDSMART_ALIASES
from ...profiles.bedsmart import LAYOUTS as BEDSMART_LAYOUTS
from ...profiles.bedsmart import NAVIGATION_LAYOUTS as BEDSMART_NAVIGATION
from ...profiles.jerome2 import ALIASES as JEROME_ALIASES
from ...profiles.jerome2 import EXCLUDED_LAYOUTS as JEROME_EXCLUDED
from ...profiles.jerome2 import LAYOUTS as JEROME_LAYOUTS
from ...profiles.lp2 import ALIASES as LP2_ALIASES
from ...profiles.lp2 import LAYOUTS as LP2_LAYOUTS
from ...profiles.richmat_page_apps import APPS as PAGE_APPS
from ...profiles.richmat_resource_apps import ALIASES, APPS, LAYOUTS
from ...profiles.sleepfunction import ALIASES as SLEEPFUNCTION_ALIASES
from ...profiles.sleepfunction import LAYOUTS as SLEEPFUNCTION_LAYOUTS

# These source screens select another layout and have no ordinary bed controls.
LAYOUT_PICKER_CHOICES: dict[str, dict[str, str]] = {
    "fortywinks": {"ZRS6:CORN": "CORN", "ZRS6:CPRN": "CPRN"},
    "superior": {"ZRS6:CORN": "CORN", "ZRS6:CPRN": "CPRN"},
}

MODEL_CHOICES: dict[str, tuple[str, ...]] = {'avocadoecobase': ('6BRM', '6CRM', '6DRM', '6ERM', '6FRM', '6HRM', 'A0RM', 'A0RN', 'A1RM', 'A2RM',
                    'A2RN', 'A3RM', 'A3RN', 'A4RN', 'A5RN', 'A6RM', 'A6RN', 'A7RM', 'A8RM', 'A9RM',
                    'A9RN', 'AARM', 'AARN', 'ABRM', 'ABRN', 'ACRM', 'ACRN', 'ADRM', 'AERM', 'AFRM',
                    'AGRM', 'AHRM', 'AIRM', 'AIRN', 'AJRM', 'AJRN', 'AKRM', 'ALRM', 'AMRM', 'ANRM',
                    'AORM', 'APRM', 'APRN', 'AQRM', 'AQRN', 'ARRM', 'ASRM', 'ASRN', 'ATRM', 'AURM',
                    'AURN', 'AVRM', 'AWRM', 'AXRM', 'AXRN', 'AYRM', 'AYRN', 'AZRM', 'B0RM', 'B1RM',
                    'B2RM', 'B2RN', 'B3RM', 'B4RM', 'B5RM', 'B6RM', 'B7RM', 'B7RN', 'B8RM', 'B8RN',
                    'B8TT', 'B9RM', 'B9TT', 'BARM', 'BBRM', 'BBRN', 'BCRM', 'BDRM', 'BERM', 'BFRM',
                    'BGRM', 'BHRM', 'BIRM', 'BJRM', 'BKRM', 'BLRM', 'BMRM', 'BNRM', 'BORM', 'BPRM',
                    'BQRM', 'BRRM', 'BSRM', 'BTRM', 'BURM', 'BVRM', 'BWRM', 'BXRM', 'BYRM', 'BZRM',
                    'C0RM', 'C1RM', 'C2RM', 'C3RM', 'C4RM', 'C5RM', 'C6RM', 'C7RM', 'C8RM', 'C9RM',
                    'CARM', 'CBRM', 'CCRM', 'CDRM', 'CERM', 'CGRM', 'CHRM', 'CIRM', 'CJRM', 'CKRM',
                    'CLRM', 'CMRM', 'CNRM', 'CORM', 'CPRM', 'CQRM', 'CRRM', 'CSRM', 'CTRM', 'CURM',
                    'CVRM', 'CWRM', 'CXRM', 'CYRM', 'CZRM', 'D0RM', 'D1RM', 'D2RM', 'D3RM', 'D4RM',
                    'D5RM', 'D6RM', 'D7RM', 'D8RM', 'D9RM', 'DARM', 'DBRM', 'DCRM', 'DDRM', 'DERM',
                    'DFRM', 'DGRM', 'DHRM', 'DIRM', 'DJRM', 'DKRM', 'DLRM', 'DMRM', 'DNRM', 'DPRM',
                    'DQRM', 'DRRM', 'DSRM', 'DTRM', 'DURM', 'DVRM', 'DWRM', 'DXRM', 'DYRM', 'DZRM',
                    'E0RM', 'E1RM', 'E2RM', 'E3RM', 'E4RM', 'E5RM', 'E6RM', 'E7RM', 'E8RM', 'E9RM',
                    'ECRM', 'EDRM', 'EFRM', 'EGRM', 'EIRM', 'EJRM', 'EKRM', 'EMRM', 'ENRM', 'EORM',
                    'EPRM', 'EQRM', 'ERRM', 'ESRM', 'ETRM', 'EURM', 'EVRM', 'EWRM', 'EXRM', 'EYRM',
                    'EZRM', 'F0RM', 'F1RM', 'F2RM', 'F3RM', 'F4RM', 'F5RM', 'F6RM', 'F7RM', 'F8RM',
                    'F9RM', 'FARM', 'FBRM', 'FCRM', 'FDRM', 'FERM', 'FFRM', 'FGRM', 'FHRM', 'FIRM',
                    'FJRM', 'FKRM', 'FLRM', 'FMRM', 'FNRM', 'FPRM', 'FQRM', 'FRRM', 'FSRM', 'FTRM',
                    'FURM', 'FVRM', 'FWRM', 'FXRM', 'FYRM', 'FZRM', 'G2RM', 'G3RM', 'G4RM', 'G5RM',
                    'G6RM', 'G7RM', 'G8RM', 'G9RM', 'GARM', 'GBRM', 'GCRM', 'GDRM', 'GERM', 'GFRM',
                    'GGRM', 'GHRM', 'GJRM', 'GKRM', 'GMRM', 'GNRM', 'GORM', 'GPRM', 'GRRM', 'GSRM',
                    'GTRM', 'GURM', 'GVRM', 'GWRM', 'GXRM', 'GYRM', 'GZRM', 'H2RM', 'H3RM', 'H5RM',
                    'H6RM', 'H7RM', 'H8RM', 'H9RM', 'HARM', 'HBRM', 'HCRM', 'HDRM', 'HERM', 'HKRM',
                    'HLRM', 'HMRM', 'HNRM', 'HPRM', 'HQRM', 'HRRM', 'HTRM', 'HURM', 'HVRM', 'HWRM',
                    'HXRM', 'HYRM', 'HZRM', 'I0RM', 'I1RM', 'I2RM', 'I3RM', 'I4RM', 'I5RM', 'I6RM',
                    'I7RM', 'I8RM', 'I9RM', 'IARM', 'IBRM', 'ICRM', 'IDRM', 'IERM', 'IFRM', 'IGRM',
                    'IHRM', 'IIRM', 'IJRM', 'IKRM', 'ILRM', 'IMRM', 'INRM', 'IORM', 'IPRM', 'IQRM',
                    'IRRM', 'ISRM', 'J2RM', 'J3RM', 'J4RM', 'J5RM', 'J6RM', 'J7RM', 'J9RM', 'JBRM',
                    'JDRM', 'JERM', 'JFRM', 'JGRM', 'JHRM', 'JJRM', 'JKRM', 'JLRM', 'JMRM', 'JNRM',
                    'JPRM', 'JQRM', 'JRRM', 'JSRM', 'JWRM', 'JZRM', 'K2RM', 'K5RM', 'K6RM', 'K7RM',
                    'K8RM', 'K9RM', 'KARM', 'KBRM', 'KCRM', 'KERM', 'KFRM', 'KGRM', 'KHRM', 'KJRM',
                    'KKRM', 'KMRM', 'KNRM', 'KPRM', 'KQRM', 'KVRM', 'KXRM', 'KYRM', 'L3RM', 'L4RM',
                    'L5RM', 'L8RM', 'L9RM', 'LCRM', 'LDRM', 'LFRM', 'LGRM', 'LJRM', 'LLRM', 'LMRM',
                    'LNRM', 'LQRM', 'LRRM', 'LSRM', 'LURM', 'LVRM', 'LWRM', 'LXRM', 'LYRM', 'LZRM',
                    'M2RM', 'M3RM', 'M4RM', 'M5RM', 'M6RM', 'M7RM', 'M8RM', 'M9RM', 'MARM', 'MCRM',
                    'MDRM', 'MERM', 'MFRM', 'MGRM', 'MLRM', 'MMRM', 'MRRM', 'O0RM', 'O1RM', 'O2RM',
                    'O3RM', 'O4RM', 'O5RM', 'O6RM', 'O7RM', 'O8RM', 'O9RM', 'OARM', 'OMRM', 'ONRM',
                    'OORM', 'OPRM', 'OQRM', 'ORRM', 'OSRM', 'OTRM', 'OURM', 'OVRM', 'OWRM', 'OXRM',
                    'OYRM', 'OZRM', 'P0RM', 'P1RM', 'P2RM', 'P3RM', 'P4RM', 'P5RM', 'P6RM', 'P9RM',
                    'QRRM', 'R2RM', 'R5RM', 'R6RM', 'RMCS', 'S9RM', 'SARM', 'T0RM', 'T1RM', 'T2RM',
                    'T3RM', 'T4RM', 'T5RM', 'T6RM', 'T7RM', 'T8RM', 'T9RM', 'TARM', 'TBRM', 'TCRM',
                    'TDRM', 'TERM', 'TEST', 'THRM', 'TLRM', 'TWRM', 'TZRM', 'U0RM', 'U1RM', 'U2RM',
                    'U3RM', 'U4RM', 'U5RM', 'U6RM', 'U7RM', 'U8RM', 'U9RM', 'UARM', 'UBRM', 'UCRM',
                    'UDRM', 'UERM', 'UFRM', 'UGRM', 'UHRM', 'UIRM', 'UJRM', 'UKRM', 'ULRM', 'UMRM',
                    'UNRM', 'UORM', 'UPRM', 'UQRM', 'URRM', 'UTRM', 'UURM', 'UVRM', 'UWRM', 'UXRM',
                    'UYRM', 'UZRM', 'V0RM', 'V1RM', 'V2RM', 'V3RM', 'V4RM', 'V5RM', 'V6RM', 'V7RM',
                    'V8RM', 'V9RM', 'VARM', 'VBRM', 'VCRM', 'VDRM', 'VERM', 'VFRM', 'VGRM', 'VHRM',
                    'VIRM', 'VJRM', 'VKRM', 'VLRM', 'VMRM', 'VNRM', 'VORM', 'VPRM', 'VQRM', 'VRRM',
                    'VSRM', 'VTRM', 'VURM', 'VVRM', 'VWRM', 'VXRM', 'VYRM', 'VZRM', 'W0RM', 'W1RM',
                    'W2RM', 'W3RM', 'W4RM', 'W5RM', 'W6RM', 'W7RM', 'W8RM', 'W9RM', 'WARM', 'WBRM',
                    'WCRM', 'WDRM', 'WERM', 'WFRM', 'WGRM', 'WHRM', 'WIRM', 'WJRM', 'WKRM', 'WLRM',
                    'WMRM', 'WNRM', 'WORM', 'WPRM', 'WQRM', 'WRRM', 'WSRM', 'WTRM', 'WURM', 'WVRM',
                    'WWRM', 'WXRM', 'WYRM', 'WZRM', 'X0RM', 'X1RM', 'X2RM', 'X4RM', 'X5RM', 'X6RM',
                    'X7RM', 'X8RM', 'X9RM', 'XARM', 'XBRM', 'XCRM', 'XDRM', 'XERM', 'XFRM', 'XGRM',
                    'XHRM', 'XIRM', 'XJRM', 'XKRM', 'XLRM', 'XMRM', 'XNRM', 'XORM', 'XPRM', 'XQRM',
                    'XRRM', 'XSRM', 'XTRM', 'XURM', 'XVRM', 'XWRM', 'XXRM', 'XYRM', 'XZRM', 'Y0RM',
                    'Y1RM', 'Y2RM', 'Y3RM', 'Y4RM', 'Y5RM', 'Y6RM', 'Y7RM', 'Y8RM', 'Y9RM', 'YARM',
                    'YBRM', 'YCRM', 'YDRM', 'YERM', 'YFRM', 'YGRM', 'YHRM', 'YIRM', 'YJRM', 'YKRM',
                    'YMRM', 'YNRM', 'YORM', 'YPRM', 'YQRM', 'YRRM', 'YSRM', 'YTRM', 'YURM', 'YVRM',
                    'YWRM', 'YXRM', 'YYRM', 'YZRM', 'Z0RM', 'Z1RM', 'Z2RM', 'Z3RM', 'Z4RM', 'Z5RM',
                    'Z6RM', 'Z7RM', 'Z8RM', 'Z9RM', 'ZARM', 'ZBRM', 'ZCRM', 'ZDRM', 'ZERM', 'ZFRM',
                    'ZGRM', 'ZHRM', 'ZIRM', 'ZJRM', 'ZKRM', 'ZLRM', 'ZMRM', 'ZNRM', 'ZORM', 'ZPRM',
                    'ZQRM', 'ZR00', 'ZR01', 'ZR10', 'ZR11', 'ZR12', 'ZR20', 'ZR21', 'ZR30', 'ZR40',
                    'ZR50', 'ZR51', 'ZR60', 'ZR70', 'ZR80', 'ZRA0', 'ZRA1', 'ZRA2', 'ZRI0', 'ZRRM',
                    'ZRS0', 'ZRS1', 'ZRS2', 'ZRS3', 'ZRS4', 'ZRS5', 'ZSRM', 'ZTRM', 'ZURM', 'ZVRM',
                    'ZWRM', 'ZXRM', 'ZYRM', 'ZZRM'),
 'coastersleep': ('6BRM', '6CRM', '6DRM', '6ERM', '6FRM', '6HRM', 'A0RM', 'A0RN', 'A1RM', 'A2RM',
                  'A2RN', 'A3RM', 'A3RN', 'A4RN', 'A5RN', 'A6RM', 'A6RN', 'A7RM', 'A8RM', 'A9RM',
                  'A9RN', 'AARM', 'AARN', 'ABRM', 'ABRN', 'ACRM', 'ACRN', 'ADRM', 'AERM', 'AFRM',
                  'AGRM', 'AHRM', 'AIRM', 'AIRN', 'AJRM', 'AJRN', 'AKRM', 'ALRM', 'AMRM', 'ANRM',
                  'AORM', 'APRM', 'APRN', 'AQRM', 'AQRN', 'ARRM', 'ASRM', 'ASRN', 'ATRM', 'AURM',
                  'AURN', 'AVRM', 'AWRM', 'AXRM', 'AXRN', 'AYRM', 'AYRN', 'AZRM', 'AZRN', 'B0RM',
                  'B1RM', 'B2RM', 'B2RN', 'B3RM', 'B4RM', 'B5RM', 'B5RN', 'B6RM', 'B7RM', 'B7RN',
                  'B8RM', 'B8RN', 'B8TT', 'B9RM', 'B9TT', 'BARM', 'BBRM', 'BBRN', 'BCRM', 'BDRM',
                  'BERM', 'BFRM', 'BGRM', 'BHRM', 'BIRM', 'BJRM', 'BKRM', 'BLRM', 'BMRM', 'BNRM',
                  'BORM', 'BPRM', 'BQRM', 'BRRM', 'BSRM', 'BTRM', 'BURM', 'BVRM', 'BWRM', 'BWRN',
                  'BXRM', 'BXRN', 'BYRM', 'BZRM', 'C0RM', 'C1RM', 'C1RN', 'C2RM', 'C2RN', 'C3RM',
                  'C4RM', 'C5RM', 'C6RM', 'C7RM', 'C8RM', 'C9RM', 'C9RN', 'CARM', 'CARN', 'CBRM',
                  'CBRN', 'CCRM', 'CDRM', 'CERM', 'CGRM', 'CHRM', 'CIRM', 'CJRM', 'CKRM', 'CLRM',
                  'CMRM', 'CNRM', 'CORM', 'CPRM', 'CQRM', 'CRRM', 'CSRM', 'CTRM', 'CURM', 'CVRM',
                  'CWRM', 'CXRM', 'CYRM', 'CZRM', 'D0RM', 'D1RM', 'D2RM', 'D3RM', 'D4RM', 'D5RM',
                  'D6RM', 'D7RM', 'D8RM', 'D9RM', 'DARM', 'DBRM', 'DCRM', 'DDRM', 'DERM', 'DFRM',
                  'DGRM', 'DHRM', 'DIRM', 'DJRM', 'DKRM', 'DLRM', 'DMRM', 'DNRM', 'DPRM', 'DQRM',
                  'DRRM', 'DSRM', 'DTRM', 'DURM', 'DVRM', 'DWRM', 'DXRM', 'DYRM', 'DZRM', 'E0RM',
                  'E1RM', 'E2RM', 'E3RM', 'E4RM', 'E5RM', 'E6RM', 'E7RM', 'E8RM', 'E9RM', 'ECRM',
                  'EDRM', 'EFRM', 'EGRM', 'EIRM', 'EJRM', 'EKRM', 'EMRM', 'ENRM', 'EORM', 'EPRM',
                  'EQRM', 'ERRM', 'ESRM', 'ETRM', 'EURM', 'EVRM', 'EWRM', 'EXRM', 'EYRM', 'EZRM',
                  'F0RM', 'F1RM', 'F2RM', 'F3RM', 'F4RM', 'F5RM', 'F6RM', 'F7RM', 'F8RM', 'F9RM',
                  'FARM', 'FBRM', 'FCRM', 'FDRM', 'FERM', 'FFRM', 'FGRM', 'FHRM', 'FIRM', 'FJRM',
                  'FKRM', 'FLRM', 'FMRM', 'FNRM', 'FPRM', 'FQRM', 'FRRM', 'FSRM', 'FTRM', 'FURM',
                  'FVRM', 'FWRM', 'FXRM', 'FYRM', 'FZRM', 'G2RM', 'G3RM', 'G4RM', 'G5RM', 'G6RM',
                  'G7RM', 'G8RM', 'G9RM', 'GARM', 'GBRM', 'GCRM', 'GDRM', 'GERM', 'GFRM', 'GGRM',
                  'GHRM', 'GJRM', 'GKRM', 'GMRM', 'GNRM', 'GORM', 'GPRM', 'GRRM', 'GSRM', 'GTRM',
                  'GURM', 'GVRM', 'GWRM', 'GXRM', 'GYRM', 'GZRM', 'H2RM', 'H3RM', 'H5RM', 'H6RM',
                  'H7RM', 'H8RM', 'H9RM', 'HARM', 'HBRM', 'HCRM', 'HDRM', 'HERM', 'HKRM', 'HLRM',
                  'HMRM', 'HNRM', 'HPRM', 'HQRM', 'HRRM', 'HTRM', 'HURM', 'HVRM', 'HWRM', 'HXRM',
                  'HYRM', 'HZRM', 'I0RM', 'I1RM', 'I2RM', 'I3RM', 'I4RM', 'I5RM', 'I6RM', 'I7RM',
                  'I8RM', 'I9RM', 'IARM', 'IBRM', 'ICRM', 'IDRM', 'IERM', 'IFRM', 'IGRM', 'IHRM',
                  'IIRM', 'IJRM', 'IKRM', 'ILRM', 'IMRM', 'INRM', 'IORM', 'IPRM', 'IQRM', 'IRRM',
                  'ISRM', 'J2RM', 'J3RM', 'J4RM', 'J5RM', 'J6RM', 'J7RM', 'J9RM', 'JBRM', 'JDRM',
                  'JERM', 'JFRM', 'JGRM', 'JHRM', 'JJRM', 'JKRM', 'JLRM', 'JMRM', 'JNRM', 'JPRM',
                  'JQRM', 'JRRM', 'JSRM', 'JWRM', 'JZRM', 'K2RM', 'K5RM', 'K6RM', 'K7RM', 'K8RM',
                  'K9RM', 'KARM', 'KBRM', 'KCRM', 'KERM', 'KFRM', 'KGRM', 'KHRM', 'KJRM', 'KKRM',
                  'KMRM', 'KNRM', 'KPRM', 'KQRM', 'KRRM', 'KURM', 'KVRM', 'KXRM', 'KYRM', 'L3RM',
                  'L4RM', 'L5RM', 'L8RM', 'L9RM', 'LCRM', 'LDRM', 'LFRM', 'LGRM', 'LJRM', 'LLRM',
                  'LMRM', 'LNRM', 'LQRM', 'LRRM', 'LSRM', 'LURM', 'LVRM', 'LWRM', 'LXRM', 'LYRM',
                  'LZRM', 'M2RM', 'M3RM', 'M4RM', 'M5RM', 'M6RM', 'M7RM', 'M8RM', 'M9RM', 'MARM',
                  'MCRM', 'MDRM', 'MERM', 'MFRM', 'MGRM', 'MLRM', 'MMRM', 'MRRM', 'O0RM', 'O1RM',
                  'O2RM', 'O3RM', 'O4RM', 'O5RM', 'O6RM', 'O7RM', 'O8RM', 'O9RM', 'OARM', 'OMRM',
                  'ONRM', 'OORM', 'OPRM', 'OQRM', 'ORRM', 'OSRM', 'OTRM', 'OURM', 'OVRM', 'OWRM',
                  'OXRM', 'OYRM', 'OZRM', 'P0RM', 'P1RM', 'P2RM', 'P3RM', 'P4RM', 'P5RM', 'P6RM',
                  'P9RM', 'QRRM', 'R2RM', 'R5RM', 'R6RM', 'RMCS', 'S9RM', 'SARM', 'T0RM', 'T1RM',
                  'T2RM', 'T3RM', 'T4RM', 'T5RM', 'T6RM', 'T7RM', 'T8RM', 'T9RM', 'TARM', 'TBRM',
                  'TCRM', 'TDRM', 'TERM', 'TEST', 'THRM', 'TLRM', 'TWRM', 'TZRM', 'U0RM', 'U1RM',
                  'U2RM', 'U3RM', 'U4RM', 'U5RM', 'U6RM', 'U7RM', 'U8RM', 'U9RM', 'UARM', 'UBRM',
                  'UCRM', 'UDRM', 'UERM', 'UFRM', 'UGRM', 'UHRM', 'UIRM', 'UJRM', 'UKRM', 'ULRM',
                  'UMRM', 'UNRM', 'UORM', 'UPRM', 'UQRM', 'URRM', 'UTRM', 'UURM', 'UVRM', 'UWRM',
                  'UXRM', 'UYRM', 'UZRM', 'V0RM', 'V1RM', 'V2RM', 'V3RM', 'V4RM', 'V5RM', 'V6RM',
                  'V7RM', 'V8RM', 'V9RM', 'VARM', 'VBRM', 'VCRM', 'VDRM', 'VERM', 'VFRM', 'VGRM',
                  'VHRM', 'VIRM', 'VJRM', 'VKRM', 'VLRM', 'VMRM', 'VNRM', 'VORM', 'VPRM', 'VQRM',
                  'VRRM', 'VSRM', 'VTRM', 'VURM', 'VVRM', 'VWRM', 'VXRM', 'VYRM', 'VZRM', 'W0RM',
                  'W1RM', 'W2RM', 'W3RM', 'W4RM', 'W5RM', 'W6RM', 'W7RM', 'W8RM', 'W9RM', 'WARM',
                  'WBRM', 'WCRM', 'WDRM', 'WERM', 'WFRM', 'WGRM', 'WHRM', 'WIRM', 'WJRM', 'WKRM',
                  'WLRM', 'WMRM', 'WNRM', 'WORM', 'WPRM', 'WQRM', 'WRRM', 'WSRM', 'WTRM', 'WURM',
                  'WVRM', 'WWRM', 'WXRM', 'WYRM', 'WZRM', 'X0RM', 'X1RM', 'X2RM', 'X4RM', 'X5RM',
                  'X6RM', 'X7RM', 'X8RM', 'X9RM', 'XARM', 'XBRM', 'XCRM', 'XDRM', 'XERM', 'XFRM',
                  'XGRM', 'XHRM', 'XIRM', 'XJRM', 'XKRM', 'XLRM', 'XMRM', 'XNRM', 'XORM', 'XPRM',
                  'XQRM', 'XRRM', 'XSRM', 'XTRM', 'XURM', 'XVRM', 'XWRM', 'XXRM', 'XYRM', 'XZRM',
                  'Y0RM', 'Y1RM', 'Y2RM', 'Y3RM', 'Y4RM', 'Y5RM', 'Y6RM', 'Y7RM', 'Y8RM', 'Y9RM',
                  'YARM', 'YBRM', 'YCRM', 'YDRM', 'YERM', 'YFRM', 'YGRM', 'YHRM', 'YIRM', 'YJRM',
                  'YKRM', 'YMRM', 'YNRM', 'YORM', 'YPRM', 'YQRM', 'YRRM', 'YSRM', 'YTRM', 'YURM',
                  'YVRM', 'YWRM', 'YXRM', 'YYRM', 'YZRM', 'Z0RM', 'Z1RM', 'Z2RM', 'Z3RM', 'Z4RM',
                  'Z5RM', 'Z6RM', 'Z7RM', 'Z8RM', 'Z9RM', 'ZARM', 'ZBRM', 'ZCRM', 'ZDRM', 'ZERM',
                  'ZFRM', 'ZGRM', 'ZHRM', 'ZIRM', 'ZJRM', 'ZKRM', 'ZLRM', 'ZMRM', 'ZNRM', 'ZORM',
                  'ZPRM', 'ZQRM', 'ZR00', 'ZR01', 'ZR10', 'ZR11', 'ZR12', 'ZR20', 'ZR21', 'ZR30',
                  'ZR40', 'ZR50', 'ZR51', 'ZR60', 'ZR70', 'ZR80', 'ZRA0', 'ZRA1', 'ZRA2', 'ZRI0',
                  'ZRRM', 'ZRS0', 'ZRS1', 'ZRS2', 'ZRS3', 'ZRS4', 'ZRS5', 'ZSRM', 'ZTRM', 'ZURM',
                  'ZVRM', 'ZWRM', 'ZXRM', 'ZYRM', 'ZZRM'),
 'fortywinks': ('6BRM', '6CRM', '6DRM', '6ERM', '6FRM', '6HRM', 'A0RM', 'A0RN', 'A1RM', 'A2RM',
                'A2RN', 'A3RM', 'A3RN', 'A4RN', 'A5RN', 'A6RM', 'A6RN', 'A7RM', 'A8RM', 'A9RM',
                'A9RN', 'AARM', 'AARN', 'ABRM', 'ABRN', 'ACRM', 'ACRN', 'ADRM', 'AERM', 'AFRM',
                'AGRM', 'AHRM', 'AIRM', 'AIRN', 'AJRM', 'AJRN', 'AKRM', 'ALRM', 'AMRM', 'ANRM',
                'AORM', 'APRM', 'APRN', 'AQRM', 'AQRN', 'ARRM', 'ASRM', 'ASRN', 'ATRM', 'AURM',
                'AURN', 'AVRM', 'AWRM', 'AXRM', 'AXRN', 'AYRM', 'AYRN', 'AZRM', 'AZRN', 'B0RM',
                'B1RM', 'B2RM', 'B2RN', 'B3RM', 'B4RM', 'B5RM', 'B5RN', 'B6RM', 'B7RM', 'B7RN',
                'B8RM', 'B8RN', 'B8TT', 'B9RM', 'B9TT', 'BARM', 'BBRM', 'BBRN', 'BCRM', 'BDRM',
                'BERM', 'BFRM', 'BGRM', 'BHRM', 'BIRM', 'BJRM', 'BKRM', 'BLRM', 'BMRM', 'BNRM',
                'BORM', 'BPRM', 'BQRM', 'BRRM', 'BSRM', 'BTRM', 'BURM', 'BVRM', 'BWRM', 'BWRN',
                'BXRM', 'BXRN', 'BYRM', 'BZRM', 'C0RM', 'C1RM', 'C1RN', 'C2RM', 'C2RN', 'C3RM',
                'C4RM', 'C5RM', 'C6RM', 'C7RM', 'C8RM', 'C9RM', 'C9RN', 'CARM', 'CARN', 'CBRM',
                'CBRN', 'CCRM', 'CCRN', 'CDRM', 'CDRN', 'CERM', 'CFRN', 'CGRM', 'CHRM', 'CHRN',
                'CIRM', 'CJRM', 'CKRM', 'CLRM', 'CLRN', 'CMRM', 'CMRN', 'CNRM', 'CORM', 'CORN',
                'CPRM', 'CPRN', 'CQRM', 'CRRM', 'CSRM', 'CTRM', 'CURM', 'CVRM', 'CVRN', 'CWRM',
                'CXRM', 'CYRM', 'CZRM', 'D0RM', 'D1RM', 'D2RM', 'D3RM', 'D4RM', 'D5RM', 'D6RM',
                'D7RM', 'D8RM', 'D9RM', 'DARM', 'DBRM', 'DCRM', 'DDRM', 'DERM', 'DFRM', 'DGRM',
                'DHRM', 'DIRM', 'DJRM', 'DKRM', 'DLRM', 'DMRM', 'DNRM', 'DPRM', 'DQRM', 'DRRM',
                'DSRM', 'DTRM', 'DURM', 'DVRM', 'DWRM', 'DXRM', 'DYRM', 'DZRM', 'E0RM', 'E1RM',
                'E2RM', 'E3RM', 'E4RM', 'E5RM', 'E6RM', 'E7RM', 'E8RM', 'E9RM', 'ECRM', 'EDRM',
                'EFRM', 'EGRM', 'EIRM', 'EJRM', 'EKRM', 'EMRM', 'ENRM', 'EORM', 'EPRM', 'EQRM',
                'ERRM', 'ESRM', 'ETRM', 'EURM', 'EVRM', 'EWRM', 'EXRM', 'EYRM', 'EZRM', 'F0RM',
                'F1RM', 'F2RM', 'F3RM', 'F4RM', 'F5RM', 'F6RM', 'F7RM', 'F8RM', 'F9RM', 'FARM',
                'FBRM', 'FCRM', 'FDRM', 'FERM', 'FFRM', 'FGRM', 'FHRM', 'FIRM', 'FJRM', 'FKRM',
                'FLRM', 'FMRM', 'FNRM', 'FPRM', 'FQRM', 'FRRM', 'FSRM', 'FTRM', 'FURM', 'FVRM',
                'FWRM', 'FXRM', 'FYRM', 'FZRM', 'G2RM', 'G3RM', 'G4RM', 'G5RM', 'G6RM', 'G7RM',
                'G8RM', 'G9RM', 'GARM', 'GBRM', 'GCRM', 'GDRM', 'GERM', 'GFRM', 'GGRM', 'GHRM',
                'GJRM', 'GKRM', 'GMRM', 'GNRM', 'GORM', 'GPRM', 'GRRM', 'GSRM', 'GTRM', 'GURM',
                'GVRM', 'GWRM', 'GXRM', 'GYRM', 'GZRM', 'H2RM', 'H3RM', 'H5RM', 'H6RM', 'H7RM',
                'H8RM', 'H9RM', 'HARM', 'HBRM', 'HCRM', 'HDRM', 'HERM', 'HKRM', 'HLRM', 'HMRM',
                'HNRM', 'HPRM', 'HQRM', 'HRRM', 'HTRM', 'HURM', 'HVRM', 'HWRM', 'HXRM', 'HYRM',
                'HZRM', 'I0RM', 'I1RM', 'I2RM', 'I3RM', 'I4RM', 'I5RM', 'I6RM', 'I7RM', 'I8RM',
                'I9RM', 'IARM', 'IBRM', 'ICRM', 'IDRM', 'IERM', 'IFRM', 'IGRM', 'IHRM', 'IIRM',
                'IJRM', 'IKRM', 'ILRM', 'IMRM', 'INRM', 'IORM', 'IPRM', 'IQRM', 'IRRM', 'ISRM',
                'J2RM', 'J3RM', 'J4RM', 'J5RM', 'J6RM', 'J7RM', 'J9RM', 'JBRM', 'JDRM', 'JERM',
                'JFRM', 'JGRM', 'JHRM', 'JJRM', 'JKRM', 'JLRM', 'JMRM', 'JNRM', 'JPRM', 'JQRM',
                'JRRM', 'JSRM', 'JWRM', 'JZRM', 'K2RM', 'K5RM', 'K6RM', 'K7RM', 'K8RM', 'K9RM',
                'KARM', 'KBRM', 'KCRM', 'KERM', 'KFRM', 'KGRM', 'KHRM', 'KJRM', 'KKRM', 'KMRM',
                'KNRM', 'KPRM', 'KQRM', 'KRRM', 'KURM', 'KVRM', 'KXRM', 'KYRM', 'L3RM', 'L4RM',
                'L5RM', 'L8RM', 'L9RM', 'LCRM', 'LDRM', 'LFRM', 'LGRM', 'LJRM', 'LLRM', 'LMRM',
                'LNRM', 'LQRM', 'LRRM', 'LSRM', 'LURM', 'LVRM', 'LWRM', 'LXRM', 'LYRM', 'LZRM',
                'M2RM', 'M3RM', 'M4RM', 'M5RM', 'M6RM', 'M7RM', 'M8RM', 'M9RM', 'MARM', 'MCRM',
                'MDRM', 'MERM', 'MFRM', 'MGRM', 'MLRM', 'MMRM', 'MRRM', 'O0RM', 'O1RM', 'O2RM',
                'O3RM', 'O4RM', 'O5RM', 'O6RM', 'O7RM', 'O8RM', 'O9RM', 'OARM', 'OMRM', 'ONRM',
                'OORM', 'OPRM', 'OQRM', 'ORRM', 'OSRM', 'OTRM', 'OURM', 'OVRM', 'OWRM', 'OXRM',
                'OYRM', 'OZRM', 'P0RM', 'P1RM', 'P2RM', 'P3RM', 'P4RM', 'P5RM', 'P6RM', 'P9RM',
                'QRRM', 'R2RM', 'R5RM', 'R6RM', 'RMCS', 'S9RM', 'SARM', 'T0RM', 'T1RM', 'T2RM',
                'T3RM', 'T4RM', 'T5RM', 'T6RM', 'T7RM', 'T8RM', 'T9RM', 'TARM', 'TBRM', 'TCRM',
                'TDRM', 'TERM', 'TEST', 'THRM', 'TLRM', 'TWRM', 'TZRM', 'U0RM', 'U1RM', 'U2RM',
                'U3RM', 'U4RM', 'U5RM', 'U6RM', 'U7RM', 'U8RM', 'U9RM', 'UARM', 'UBRM', 'UCRM',
                'UDRM', 'UERM', 'UFRM', 'UGRM', 'UHRM', 'UIRM', 'UJRM', 'UKRM', 'ULRM', 'UMRM',
                'UNRM', 'UORM', 'UPRM', 'UQRM', 'URRM', 'UTRM', 'UURM', 'UVRM', 'UWRM', 'UXRM',
                'UYRM', 'UZRM', 'V0RM', 'V1RM', 'V2RM', 'V3RM', 'V4RM', 'V5RM', 'V6RM', 'V7RM',
                'V8RM', 'V9RM', 'VARM', 'VBRM', 'VCRM', 'VDRM', 'VERM', 'VFRM', 'VGRM', 'VHRM',
                'VIRM', 'VJRM', 'VKRM', 'VLRM', 'VMRM', 'VNRM', 'VORM', 'VPRM', 'VQRM', 'VRRM',
                'VSRM', 'VTRM', 'VURM', 'VVRM', 'VWRM', 'VXRM', 'VYRM', 'VZRM', 'W0RM', 'W1RM',
                'W2RM', 'W3RM', 'W4RM', 'W5RM', 'W6RM', 'W7RM', 'W8RM', 'W9RM', 'WARM', 'WBRM',
                'WCRM', 'WDRM', 'WERM', 'WFRM', 'WGRM', 'WHRM', 'WIRM', 'WJRM', 'WKRM', 'WLRM',
                'WMRM', 'WNRM', 'WORM', 'WPRM', 'WQRM', 'WRRM', 'WSRM', 'WTRM', 'WURM', 'WVRM',
                'WWRM', 'WXRM', 'WYRM', 'WZRM', 'X0RM', 'X1RM', 'X2RM', 'X4RM', 'X5RM', 'X6RM',
                'X7RM', 'X8RM', 'X9RM', 'XARM', 'XBRM', 'XCRM', 'XDRM', 'XERM', 'XFRM', 'XGRM',
                'XHRM', 'XIRM', 'XJRM', 'XKRM', 'XLRM', 'XMRM', 'XNRM', 'XORM', 'XPRM', 'XQRM',
                'XRRM', 'XSRM', 'XTRM', 'XURM', 'XVRM', 'XWRM', 'XXRM', 'XYRM', 'XZRM', 'Y0RM',
                'Y1RM', 'Y2RM', 'Y3RM', 'Y4RM', 'Y5RM', 'Y6RM', 'Y7RM', 'Y8RM', 'Y9RM', 'YARM',
                'YBRM', 'YCRM', 'YDRM', 'YERM', 'YFRM', 'YGRM', 'YHRM', 'YIRM', 'YJRM', 'YKRM',
                'YMRM', 'YNRM', 'YORM', 'YPRM', 'YQRM', 'YRRM', 'YSRM', 'YTRM', 'YURM', 'YVRM',
                'YWRM', 'YXRM', 'YYRM', 'YZRM', 'Z0RM', 'Z1RM', 'Z2RM', 'Z3RM', 'Z4RM', 'Z5RM',
                'Z6RM', 'Z7RM', 'Z8RM', 'Z9RM', 'ZARM', 'ZBRM', 'ZCRM', 'ZDRM', 'ZERM', 'ZFRM',
                'ZGRM', 'ZHRM', 'ZIRM', 'ZJRM', 'ZKRM', 'ZLRM', 'ZMRM', 'ZNRM', 'ZORM', 'ZPRM',
                'ZQRM', 'ZR00', 'ZR01', 'ZR10', 'ZR11', 'ZR12', 'ZR20', 'ZR21', 'ZR30', 'ZR40',
                'ZR50', 'ZR51', 'ZR60', 'ZR70', 'ZR80', 'ZRA0', 'ZRA1', 'ZRA2', 'ZRI0', 'ZRRM',
                'ZRS0', 'ZRS1', 'ZRS2', 'ZRS3', 'ZRS4', 'ZRS5', 'ZRS6', 'ZSRM', 'ZTRM', 'ZURM',
                'ZVRM', 'ZWRM', 'ZXRM', 'ZYRM', 'ZZRM'),
 'milemont': ('6BRM', '6CRM', '6DRM', '6ERM', '6FRM', '6HRM', 'A0RM', 'A0RN', 'A1RM', 'A2RM',
              'A2RN', 'A3RM', 'A3RN', 'A4RN', 'A5RN', 'A6RM', 'A6RN', 'A7RM', 'A8RM', 'A9RM',
              'A9RN', 'AARM', 'AARN', 'ABRM', 'ABRN', 'ACRM', 'ACRN', 'ADRM', 'AERM', 'AFRM',
              'AGRM', 'AHRM', 'AIRM', 'AIRN', 'AJRM', 'AJRN', 'AKRM', 'ALRM', 'AMRM', 'ANRM',
              'AORM', 'APRM', 'APRN', 'AQRM', 'AQRN', 'ARRM', 'ASRM', 'ASRN', 'ATRM', 'AURM',
              'AURN', 'AVRM', 'AWRM', 'AXRM', 'AXRN', 'AYRM', 'AYRN', 'AZRM', 'B0RM', 'B1RM',
              'B2RM', 'B3RM', 'B4RM', 'B5RM', 'B6RM', 'B7RM', 'B8RM', 'B8TT', 'B9RM', 'B9TT',
              'BARM', 'BBRM', 'BCRM', 'BDRM', 'BERM', 'BFRM', 'BGRM', 'BHRM', 'BIRM', 'BJRM',
              'BKRM', 'BLRM', 'BMRM', 'BNRM', 'BORM', 'BPRM', 'BQRM', 'BRRM', 'BSRM', 'BTRM',
              'BURM', 'BVRM', 'BWRM', 'BXRM', 'BYRM', 'BZRM', 'C0RM', 'C1RM', 'C2RM', 'C3RM',
              'C4RM', 'C5RM', 'C6RM', 'C7RM', 'C8RM', 'C9RM', 'CARM', 'CBRM', 'CCRM', 'CDRM',
              'CERM', 'CGRM', 'CHRM', 'CIRM', 'CJRM', 'CKRM', 'CLRM', 'CMRM', 'CNRM', 'CORM',
              'CPRM', 'CQRM', 'CRRM', 'CSRM', 'CTRM', 'CURM', 'CVRM', 'CWRM', 'CXRM', 'CYRM',
              'CZRM', 'D0RM', 'D1RM', 'D2RM', 'D3RM', 'D4RM', 'D5RM', 'D6RM', 'D7RM', 'D8RM',
              'D9RM', 'DARM', 'DBRM', 'DCRM', 'DDRM', 'DERM', 'DFRM', 'DGRM', 'DHRM', 'DIRM',
              'DJRM', 'DKRM', 'DLRM', 'DMRM', 'DNRM', 'DPRM', 'DQRM', 'DRRM', 'DSRM', 'DTRM',
              'DURM', 'DVRM', 'DWRM', 'DXRM', 'DYRM', 'DZRM', 'E0RM', 'E1RM', 'E2RM', 'E3RM',
              'E4RM', 'E5RM', 'E6RM', 'E7RM', 'E8RM', 'E9RM', 'ECRM', 'EDRM', 'EFRM', 'EGRM',
              'EIRM', 'EJRM', 'EKRM', 'EMRM', 'ENRM', 'EORM', 'EPRM', 'EQRM', 'ERRM', 'ESRM',
              'ETRM', 'EURM', 'EVRM', 'EWRM', 'EXRM', 'EYRM', 'EZRM', 'F0RM', 'F1RM', 'F2RM',
              'F3RM', 'F4RM', 'F5RM', 'F6RM', 'F7RM', 'F8RM', 'F9RM', 'FARM', 'FBRM', 'FCRM',
              'FDRM', 'FERM', 'FFRM', 'FGRM', 'FHRM', 'FIRM', 'FJRM', 'FKRM', 'FLRM', 'FMRM',
              'FNRM', 'FPRM', 'FQRM', 'FRRM', 'FSRM', 'FTRM', 'FURM', 'FVRM', 'FWRM', 'FXRM',
              'FYRM', 'FZRM', 'G2RM', 'G3RM', 'G4RM', 'G5RM', 'G6RM', 'G7RM', 'G8RM', 'G9RM',
              'GARM', 'GBRM', 'GCRM', 'GDRM', 'GERM', 'GFRM', 'GGRM', 'GHRM', 'GJRM', 'GKRM',
              'GMRM', 'GNRM', 'GORM', 'GPRM', 'GRRM', 'GSRM', 'GTRM', 'GURM', 'GVRM', 'GWRM',
              'GXRM', 'GYRM', 'GZRM', 'H2RM', 'H3RM', 'H5RM', 'H6RM', 'H7RM', 'H8RM', 'H9RM',
              'HARM', 'HBRM', 'HCRM', 'HDRM', 'HERM', 'HKRM', 'HLRM', 'HMRM', 'HNRM', 'HPRM',
              'HQRM', 'HRRM', 'HTRM', 'HURM', 'HVRM', 'HWRM', 'HXRM', 'HYRM', 'HZRM', 'I0RM',
              'I1RM', 'I2RM', 'I3RM', 'I4RM', 'I5RM', 'I6RM', 'I7RM', 'I8RM', 'I9RM', 'IARM',
              'IBRM', 'ICRM', 'IDRM', 'IERM', 'IFRM', 'IGRM', 'IHRM', 'IIRM', 'IJRM', 'IKRM',
              'ILRM', 'IMRM', 'INRM', 'IORM', 'IPRM', 'IQRM', 'IRRM', 'ISRM', 'J2RM', 'J3RM',
              'J4RM', 'J5RM', 'J6RM', 'J7RM', 'J9RM', 'JBRM', 'JDRM', 'JERM', 'JFRM', 'JGRM',
              'JHRM', 'JJRM', 'JKRM', 'JLRM', 'JMRM', 'JNRM', 'JPRM', 'JQRM', 'JRRM', 'JSRM',
              'JWRM', 'JZRM', 'K2RM', 'K5RM', 'K6RM', 'K7RM', 'K8RM', 'K9RM', 'KARM', 'KBRM',
              'KCRM', 'KERM', 'KFRM', 'KGRM', 'KHRM', 'KJRM', 'KKRM', 'KMRM', 'KNRM', 'KPRM',
              'KQRM', 'KVRM', 'KXRM', 'KYRM', 'L3RM', 'L4RM', 'L5RM', 'L8RM', 'L9RM', 'LCRM',
              'LDRM', 'LFRM', 'LGRM', 'LJRM', 'LLRM', 'LMRM', 'LNRM', 'LQRM', 'LRRM', 'LSRM',
              'LURM', 'LVRM', 'LWRM', 'LXRM', 'LYRM', 'LZRM', 'M2RM', 'M3RM', 'M4RM', 'M5RM',
              'M6RM', 'M7RM', 'M8RM', 'M9RM', 'MARM', 'MCRM', 'MDRM', 'MERM', 'MFRM', 'MGRM',
              'MLRM', 'MMRM', 'MRRM', 'O0RM', 'O1RM', 'O2RM', 'O3RM', 'O4RM', 'O5RM', 'O6RM',
              'O7RM', 'O8RM', 'O9RM', 'OARM', 'OMRM', 'ONRM', 'OORM', 'OPRM', 'OQRM', 'ORRM',
              'OSRM', 'OTRM', 'OURM', 'OVRM', 'OWRM', 'OXRM', 'OYRM', 'OZRM', 'P0RM', 'P1RM',
              'P2RM', 'P3RM', 'P4RM', 'P5RM', 'P6RM', 'P9RM', 'QRRM', 'R2RM', 'R5RM', 'R6RM',
              'RMCS', 'S9RM', 'SARM', 'T0RM', 'T1RM', 'T2RM', 'T3RM', 'T4RM', 'T5RM', 'T6RM',
              'T7RM', 'T8RM', 'T9RM', 'TARM', 'TBRM', 'TCRM', 'TDRM', 'TERM', 'TEST', 'THRM',
              'TLRM', 'TWRM', 'TZRM', 'U0RM', 'U1RM', 'U2RM', 'U3RM', 'U4RM', 'U5RM', 'U6RM',
              'U7RM', 'U8RM', 'U9RM', 'UARM', 'UBRM', 'UCRM', 'UDRM', 'UERM', 'UFRM', 'UGRM',
              'UHRM', 'UIRM', 'UJRM', 'UKRM', 'ULRM', 'UMRM', 'UNRM', 'UORM', 'UPRM', 'UQRM',
              'URRM', 'UTRM', 'UURM', 'UVRM', 'UWRM', 'UXRM', 'UYRM', 'UZRM', 'V0RM', 'V1RM',
              'V2RM', 'V3RM', 'V4RM', 'V5RM', 'V6RM', 'V7RM', 'V8RM', 'V9RM', 'VARM', 'VBRM',
              'VCRM', 'VDRM', 'VERM', 'VFRM', 'VGRM', 'VHRM', 'VIRM', 'VJRM', 'VKRM', 'VLRM',
              'VMRM', 'VNRM', 'VORM', 'VPRM', 'VQRM', 'VRRM', 'VSRM', 'VTRM', 'VURM', 'VVRM',
              'VWRM', 'VXRM', 'VYRM', 'VZRM', 'W0RM', 'W1RM', 'W2RM', 'W3RM', 'W4RM', 'W5RM',
              'W6RM', 'W7RM', 'W8RM', 'W9RM', 'WARM', 'WBRM', 'WCRM', 'WDRM', 'WERM', 'WFRM',
              'WGRM', 'WHRM', 'WIRM', 'WJRM', 'WKRM', 'WLRM', 'WMRM', 'WNRM', 'WORM', 'WPRM',
              'WQRM', 'WRRM', 'WSRM', 'WTRM', 'WURM', 'WVRM', 'WWRM', 'WXRM', 'WYRM', 'WZRM',
              'X0RM', 'X1RM', 'X2RM', 'X4RM', 'X5RM', 'X6RM', 'X7RM', 'X8RM', 'X9RM', 'XARM',
              'XBRM', 'XCRM', 'XDRM', 'XERM', 'XFRM', 'XGRM', 'XHRM', 'XIRM', 'XJRM', 'XKRM',
              'XLRM', 'XMRM', 'XNRM', 'XORM', 'XPRM', 'XQRM', 'XRRM', 'XSRM', 'XTRM', 'XURM',
              'XVRM', 'XWRM', 'XXRM', 'XYRM', 'XZRM', 'Y0RM', 'Y1RM', 'Y2RM', 'Y3RM', 'Y4RM',
              'Y5RM', 'Y6RM', 'Y7RM', 'Y8RM', 'Y9RM', 'YARM', 'YBRM', 'YCRM', 'YDRM', 'YERM',
              'YFRM', 'YGRM', 'YHRM', 'YIRM', 'YJRM', 'YKRM', 'YMRM', 'YNRM', 'YORM', 'YPRM',
              'YQRM', 'YRRM', 'YSRM', 'YTRM', 'YURM', 'YVRM', 'YWRM', 'YXRM', 'YYRM', 'YZRM',
              'Z0RM', 'Z1RM', 'Z2RM', 'Z3RM', 'Z4RM', 'Z5RM', 'Z6RM', 'Z7RM', 'Z8RM', 'Z9RM',
              'ZARM', 'ZBRM', 'ZCRM', 'ZDRM', 'ZERM', 'ZFRM', 'ZGRM', 'ZHRM', 'ZIRM', 'ZJRM',
              'ZKRM', 'ZLRM', 'ZMRM', 'ZNRM', 'ZORM', 'ZPRM', 'ZQRM', 'ZR00', 'ZR01', 'ZR10',
              'ZR11', 'ZR12', 'ZR20', 'ZR21', 'ZR30', 'ZR40', 'ZR50', 'ZR51', 'ZR60', 'ZR70',
              'ZR80', 'ZRA0', 'ZRA1', 'ZRA2', 'ZRI0', 'ZRRM', 'ZRS0', 'ZRS1', 'ZRS2', 'ZRS3',
              'ZRS4', 'ZRS5', 'ZSRM', 'ZTRM', 'ZURM', 'ZVRM', 'ZWRM', 'ZXRM', 'ZYRM', 'ZZRM'),
 'superior': ('6BRM', '6CRM', '6DRM', '6ERM', '6FRM', '6HRM', 'A0RM', 'A0RN', 'A1RM', 'A2RM',
              'A2RN', 'A3RM', 'A3RN', 'A4RN', 'A5RN', 'A6RM', 'A6RN', 'A7RM', 'A8RM', 'A9RM',
              'A9RN', 'AARM', 'AARN', 'ABRM', 'ABRN', 'ACRM', 'ACRN', 'ADRM', 'AERM', 'AFRM',
              'AGRM', 'AHRM', 'AIRM', 'AIRN', 'AJRM', 'AJRN', 'AKRM', 'ALRM', 'AMRM', 'ANRM',
              'AORM', 'APRM', 'APRN', 'AQRM', 'AQRN', 'ARRM', 'ASRM', 'ASRN', 'ATRM', 'AURM',
              'AURN', 'AVRM', 'AWRM', 'AXRM', 'AXRN', 'AYRM', 'AYRN', 'AZRM', 'AZRN', 'B0RM',
              'B1RM', 'B2RM', 'B2RN', 'B3RM', 'B4RM', 'B5RM', 'B5RN', 'B6RM', 'B7RM', 'B7RN',
              'B8RM', 'B8RN', 'B8TT', 'B9RM', 'B9TT', 'BARM', 'BBRM', 'BBRN', 'BCRM', 'BDRM',
              'BERM', 'BFRM', 'BGRM', 'BHRM', 'BIRM', 'BJRM', 'BKRM', 'BLRM', 'BMRM', 'BNRM',
              'BORM', 'BPRM', 'BQRM', 'BRRM', 'BSRM', 'BTRM', 'BURM', 'BVRM', 'BWRM', 'BWRN',
              'BXRM', 'BXRN', 'BYRM', 'BZRM', 'C0RM', 'C1RM', 'C1RN', 'C2RM', 'C2RN', 'C3RM',
              'C4RM', 'C5RM', 'C6RM', 'C7RM', 'C8RM', 'C9RM', 'C9RN', 'CARM', 'CARN', 'CBRM',
              'CBRN', 'CCRM', 'CCRN', 'CDRM', 'CDRN', 'CERM', 'CFRN', 'CGRM', 'CHRM', 'CHRN',
              'CIRM', 'CJRM', 'CKRM', 'CLRM', 'CLRN', 'CMRM', 'CMRN', 'CNRM', 'CORM', 'CORN',
              'CPRM', 'CPRN', 'CQRM', 'CRRM', 'CSRM', 'CTRM', 'CURM', 'CVRM', 'CVRN', 'CWRM',
              'CXRM', 'CYRM', 'CZRM', 'D0RM', 'D1RM', 'D2RM', 'D3RM', 'D4RM', 'D5RM', 'D6RM',
              'D7RM', 'D8RM', 'D9RM', 'DARM', 'DBRM', 'DCRM', 'DDRM', 'DERM', 'DFRM', 'DGRM',
              'DHRM', 'DIRM', 'DJRM', 'DKRM', 'DLRM', 'DMRM', 'DNRM', 'DPRM', 'DQRM', 'DRRM',
              'DSRM', 'DTRM', 'DURM', 'DVRM', 'DWRM', 'DXRM', 'DYRM', 'DZRM', 'E0RM', 'E1RM',
              'E2RM', 'E3RM', 'E4RM', 'E5RM', 'E6RM', 'E7RM', 'E8RM', 'E9RM', 'ECRM', 'EDRM',
              'EFRM', 'EGRM', 'EIRM', 'EJRM', 'EKRM', 'EMRM', 'ENRM', 'EORM', 'EPRM', 'EQRM',
              'ERRM', 'ESRM', 'ETRM', 'EURM', 'EVRM', 'EWRM', 'EXRM', 'EYRM', 'EZRM', 'F0RM',
              'F1RM', 'F2RM', 'F3RM', 'F4RM', 'F5RM', 'F6RM', 'F7RM', 'F8RM', 'F9RM', 'FARM',
              'FBRM', 'FCRM', 'FDRM', 'FERM', 'FFRM', 'FGRM', 'FHRM', 'FIRM', 'FJRM', 'FKRM',
              'FLRM', 'FMRM', 'FNRM', 'FPRM', 'FQRM', 'FRRM', 'FSRM', 'FTRM', 'FURM', 'FVRM',
              'FWRM', 'FXRM', 'FYRM', 'FZRM', 'G2RM', 'G3RM', 'G4RM', 'G5RM', 'G6RM', 'G7RM',
              'G8RM', 'G9RM', 'GARM', 'GBRM', 'GCRM', 'GDRM', 'GERM', 'GFRM', 'GGRM', 'GHRM',
              'GJRM', 'GKRM', 'GMRM', 'GNRM', 'GORM', 'GPRM', 'GRRM', 'GSRM', 'GTRM', 'GURM',
              'GVRM', 'GWRM', 'GXRM', 'GYRM', 'GZRM', 'H2RM', 'H3RM', 'H5RM', 'H6RM', 'H7RM',
              'H8RM', 'H9RM', 'HARM', 'HBRM', 'HCRM', 'HDRM', 'HERM', 'HKRM', 'HLRM', 'HMRM',
              'HNRM', 'HPRM', 'HQRM', 'HRRM', 'HTRM', 'HURM', 'HVRM', 'HWRM', 'HXRM', 'HYRM',
              'HZRM', 'I0RM', 'I1RM', 'I2RM', 'I3RM', 'I4RM', 'I5RM', 'I6RM', 'I7RM', 'I8RM',
              'I9RM', 'IARM', 'IBRM', 'ICRM', 'IDRM', 'IERM', 'IFRM', 'IGRM', 'IHRM', 'IIRM',
              'IJRM', 'IKRM', 'ILRM', 'IMRM', 'INRM', 'IORM', 'IPRM', 'IQRM', 'IRRM', 'ISRM',
              'J2RM', 'J3RM', 'J4RM', 'J5RM', 'J6RM', 'J7RM', 'J9RM', 'JBRM', 'JDRM', 'JERM',
              'JFRM', 'JGRM', 'JHRM', 'JJRM', 'JKRM', 'JLRM', 'JMRM', 'JNRM', 'JPRM', 'JQRM',
              'JRRM', 'JSRM', 'JWRM', 'JZRM', 'K2RM', 'K5RM', 'K6RM', 'K7RM', 'K8RM', 'K9RM',
              'KARM', 'KBRM', 'KCRM', 'KERM', 'KFRM', 'KGRM', 'KHRM', 'KJRM', 'KKRM', 'KMRM',
              'KNRM', 'KPRM', 'KQRM', 'KRRM', 'KURM', 'KVRM', 'KXRM', 'KYRM', 'L3RM', 'L4RM',
              'L5RM', 'L8RM', 'L9RM', 'LCRM', 'LDRM', 'LFRM', 'LGRM', 'LJRM', 'LLRM', 'LMRM',
              'LNRM', 'LQRM', 'LRRM', 'LSRM', 'LURM', 'LVRM', 'LWRM', 'LXRM', 'LYRM', 'LZRM',
              'M2RM', 'M3RM', 'M4RM', 'M5RM', 'M6RM', 'M7RM', 'M8RM', 'M9RM', 'MARM', 'MCRM',
              'MDRM', 'MERM', 'MFRM', 'MGRM', 'MLRM', 'MMRM', 'MRRM', 'O0RM', 'O1RM', 'O2RM',
              'O3RM', 'O4RM', 'O5RM', 'O6RM', 'O7RM', 'O8RM', 'O9RM', 'OARM', 'OMRM', 'ONRM',
              'OORM', 'OPRM', 'OQRM', 'ORRM', 'OSRM', 'OTRM', 'OURM', 'OVRM', 'OWRM', 'OXRM',
              'OYRM', 'OZRM', 'P0RM', 'P1RM', 'P2RM', 'P3RM', 'P4RM', 'P5RM', 'P6RM', 'P9RM',
              'QRRM', 'R2RM', 'R5RM', 'R6RM', 'RMCS', 'S9RM', 'SARM', 'T0RM', 'T1RM', 'T2RM',
              'T3RM', 'T4RM', 'T5RM', 'T6RM', 'T7RM', 'T8RM', 'T9RM', 'TARM', 'TBRM', 'TCRM',
              'TDRM', 'TERM', 'TEST', 'THRM', 'TLRM', 'TWRM', 'TZRM', 'U0RM', 'U1RM', 'U2RM',
              'U3RM', 'U4RM', 'U5RM', 'U6RM', 'U7RM', 'U8RM', 'U9RM', 'UARM', 'UBRM', 'UCRM',
              'UDRM', 'UERM', 'UFRM', 'UGRM', 'UHRM', 'UIRM', 'UJRM', 'UKRM', 'ULRM', 'UMRM',
              'UNRM', 'UORM', 'UPRM', 'UQRM', 'URRM', 'UTRM', 'UURM', 'UVRM', 'UWRM', 'UXRM',
              'UYRM', 'UZRM', 'V0RM', 'V1RM', 'V2RM', 'V3RM', 'V4RM', 'V5RM', 'V6RM', 'V7RM',
              'V8RM', 'V9RM', 'VARM', 'VBRM', 'VCRM', 'VDRM', 'VERM', 'VFRM', 'VGRM', 'VHRM',
              'VIRM', 'VJRM', 'VKRM', 'VLRM', 'VMRM', 'VNRM', 'VORM', 'VPRM', 'VQRM', 'VRRM',
              'VSRM', 'VTRM', 'VURM', 'VVRM', 'VWRM', 'VXRM', 'VYRM', 'VZRM', 'W0RM', 'W1RM',
              'W2RM', 'W3RM', 'W4RM', 'W5RM', 'W6RM', 'W7RM', 'W8RM', 'W9RM', 'WARM', 'WBRM',
              'WCRM', 'WDRM', 'WERM', 'WFRM', 'WGRM', 'WHRM', 'WIRM', 'WJRM', 'WKRM', 'WLRM',
              'WMRM', 'WNRM', 'WORM', 'WPRM', 'WQRM', 'WRRM', 'WSRM', 'WTRM', 'WURM', 'WVRM',
              'WWRM', 'WXRM', 'WYRM', 'WZRM', 'X0RM', 'X1RM', 'X2RM', 'X4RM', 'X5RM', 'X6RM',
              'X7RM', 'X8RM', 'X9RM', 'XARM', 'XBRM', 'XCRM', 'XDRM', 'XERM', 'XFRM', 'XGRM',
              'XHRM', 'XIRM', 'XJRM', 'XKRM', 'XLRM', 'XMRM', 'XNRM', 'XORM', 'XPRM', 'XQRM',
              'XRRM', 'XSRM', 'XTRM', 'XURM', 'XVRM', 'XWRM', 'XXRM', 'XYRM', 'XZRM', 'Y0RM',
              'Y1RM', 'Y2RM', 'Y3RM', 'Y4RM', 'Y5RM', 'Y6RM', 'Y7RM', 'Y8RM', 'Y9RM', 'YARM',
              'YBRM', 'YCRM', 'YDRM', 'YERM', 'YFRM', 'YGRM', 'YHRM', 'YIRM', 'YJRM', 'YKRM',
              'YMRM', 'YNRM', 'YORM', 'YPRM', 'YQRM', 'YRRM', 'YSRM', 'YTRM', 'YURM', 'YVRM',
              'YWRM', 'YXRM', 'YYRM', 'YZRM', 'Z0RM', 'Z1RM', 'Z2RM', 'Z3RM', 'Z4RM', 'Z5RM',
              'Z6RM', 'Z7RM', 'Z8RM', 'Z9RM', 'ZARM', 'ZBRM', 'ZCRM', 'ZDRM', 'ZERM', 'ZFRM',
              'ZGRM', 'ZHRM', 'ZIRM', 'ZJRM', 'ZKRM', 'ZLRM', 'ZMRM', 'ZNRM', 'ZORM', 'ZPRM',
              'ZQRM', 'ZR00', 'ZR01', 'ZR10', 'ZR11', 'ZR12', 'ZR20', 'ZR21', 'ZR30', 'ZR40',
              'ZR50', 'ZR51', 'ZR60', 'ZR70', 'ZR80', 'ZRA0', 'ZRA1', 'ZRA2', 'ZRI0', 'ZRRM',
              'ZRS0', 'ZRS1', 'ZRS2', 'ZRS3', 'ZRS4', 'ZRS5', 'ZRS6', 'ZSRM', 'ZTRM', 'ZURM',
              'ZVRM', 'ZWRM', 'ZXRM', 'ZYRM', 'ZZRM')}


# The source manual/QR path admits only four-character package-local aliases.
MANUAL_ALIASES = {'avocadoecobase': {'400I': 'A0RM', '800I': 'A1RM', '200I': 'A8RM', 'B6RU': 'B6RM', 'COOL': 'QRRM', 'ZR90': 'S9RM', 'ZRS4': 'ZRS4', 'ZRS5': 'ZRS5'}, 'coastersleep': {'400I': 'A0RM', '800I': 'A1RM', '200I': 'A8RM', 'B6RU': 'B6RM', 'COOL': 'QRRM', 'ZR90': 'S9RM', 'ZRS4': 'ZRS4', 'ZRS5': 'ZRS5'}, 'fortywinks': {'400I': 'A0RM', '800I': 'A1RM', '200I': 'A8RM', 'B6RU': 'B6RM', 'COOL': 'QRRM', 'ZR90': 'S9RM', 'ZRS4': 'ZRS4', 'ZRS5': 'ZRS5', 'ZRS6': 'ZRS6'}, 'milemont': {'400I': 'A0RM', '800I': 'A1RM', '200I': 'A8RM', 'B6RU': 'B6RM', 'COOL': 'QRRM', 'ZR90': 'S9RM', 'ZRS4': 'ZRS4', 'ZRS5': 'ZRS5'}, 'superior': {'400I': 'A0RM', '800I': 'A1RM', '200I': 'A8RM', 'B6RU': 'B6RM', 'COOL': 'QRRM', 'ZR90': 'S9RM', 'ZRS4': 'ZRS4', 'ZRS5': 'ZRS5', 'ZRS6': 'ZRS6'}}


# Luuna Rise and Power Cool retain their own accepted layout domains.
MODEL_CHOICES['luunarise2'] = (
    '6BRM', '6CRM', '6DRM', '6ERM', '6FRM', '6HRM', 'A0RM', 'A1RM', 'A2RM', 'A3RM', 'A6RM', 'A7RM', 'A8RM', 'A9RM', 'AARM', 'ABRM', 'ACRM', 'ADRM', 'AERM', 'AFRM', 'AGRM', 'AHRM', 'AIRM', 'AJRM', 'AKRM', 'ALRM', 'AMRM', 'ANRM', 'AORM', 'APRM', 'AQRM', 'ARRM', 'ASRM', 'ATRM', 'AURM', 'AVRM', 'AWRM', 'AXRM', 'AYRM', 'AZRM', 'B0RM', 'B1RM', 'B2RM', 'B3RM', 'B4RM', 'B5RM', 'B6RM', 'B7RM', 'B8RM', 'B8TT', 'B9RM', 'B9TT', 'BARM', 'BBRM', 'BCRM', 'BDRM', 'BERM', 'BFRM', 'BGRM', 'BHRM', 'BIRM', 'BJRM', 'BKRM', 'BLRM', 'BMRM', 'BNRM', 'BORM', 'BPRM', 'BQRM', 'BRRM', 'BSRM', 'BTRM', 'BURM', 'BVRM', 'BWRM', 'BXRM', 'BYRM', 'BZRM', 'C0RM', 'C1RM', 'C2RM', 'C3RM', 'C4RM', 'C5RM', 'C6RM', 'C7RM', 'C8RM', 'C9RM', 'CARM', 'CBRM', 'CCRM', 'CDRM', 'CERM', 'CGRM', 'CHRM', 'CIRM', 'CJRM', 'CKRM', 'CLRM', 'CMRM', 'CNRM', 'CORM', 'CPRM', 'CQRM', 'CRRM', 'CSRM', 'CTRM', 'CURM', 'CVRM', 'CWRM', 'CXRM', 'CYRM', 'CZRM', 'D0RM', 'D1RM', 'D2RM', 'D3RM', 'D4RM', 'D5RM', 'D6RM', 'D7RM', 'D8RM', 'D9RM', 'DARM', 'DBRM', 'DCRM', 'DDRM', 'DERM', 'DFRM', 'DGRM', 'DHRM', 'DIRM', 'DJRM', 'DKRM', 'DLRM', 'DMRM', 'DNRM', 'DPRM', 'DQRM', 'DRRM', 'DSRM', 'DTRM', 'DURM', 'DVRM', 'DWRM', 'DXRM', 'DYRM', 'DZRM', 'E0RM', 'E1RM', 'E2RM', 'E3RM', 'E4RM', 'E5RM', 'E6RM', 'E7RM', 'E8RM', 'E9RM', 'ECRM', 'EDRM', 'EFRM', 'EGRM', 'EIRM', 'EJRM', 'EKRM', 'EMRM', 'ENRM', 'EORM', 'EPRM', 'EQRM', 'ERRM', 'ESRM', 'ETRM', 'EURM', 'EVRM', 'EWRM', 'EXRM', 'EYRM', 'EZRM', 'F0RM', 'F1RM', 'F2RM', 'F3RM', 'F4RM', 'F5RM', 'F6RM', 'F7RM', 'F8RM', 'F9RM', 'FARM', 'FBRM', 'FCRM', 'FDRM', 'FERM', 'FFRM', 'FGRM', 'FHRM', 'FIRM', 'FJRM', 'FKRM', 'FLRM', 'FMRM', 'FNRM', 'FPRM', 'FQRM', 'FRRM', 'FSRM', 'FTRM', 'FURM', 'FVRM', 'FWRM', 'FXRM', 'FYRM', 'FZRM', 'G2RM', 'G3RM', 'G4RM', 'G5RM', 'G6RM', 'G7RM', 'G8RM', 'G9RM', 'GARM', 'GBRM', 'GCRM', 'GDRM', 'GERM', 'GFRM', 'GGRM', 'GHRM', 'GJRM', 'GKRM', 'GMRM', 'GNRM', 'GORM', 'GPRM', 'GRRM', 'GSRM', 'GTRM', 'GURM', 'GVRM', 'GWRM', 'GXRM', 'GYRM', 'GZRM', 'H2RM', 'H3RM', 'H5RM', 'H6RM', 'H7RM', 'H8RM', 'H9RM', 'HARM', 'HBRM', 'HCRM', 'HDRM', 'HERM', 'HKRM', 'HLRM', 'HMRM', 'HNRM', 'HPRM', 'HQRM', 'HRRM', 'HTRM', 'HURM', 'HVRM', 'HWRM', 'HXRM', 'HYRM', 'I0RM', 'I1RM', 'I2RM', 'I3RM', 'I4RM', 'I5RM', 'I6RM', 'I7RM', 'I8RM', 'I9RM', 'IARM', 'IBRM', 'ICRM', 'IDRM', 'IERM', 'IFRM', 'IGRM', 'IHRM', 'IIRM', 'IJRM', 'IKRM', 'ILRM', 'IMRM', 'INRM', 'IORM', 'IPRM', 'IQRM', 'IRRM', 'ISRM', 'M3RM', 'M4RM', 'M5RM', 'M6RM', 'M7RM', 'M9RM', 'MARM', 'MLRM', 'MMRM', 'MRRM', 'O0RM', 'O1RM', 'O2RM', 'O3RM', 'O4RM', 'O5RM', 'O6RM', 'O7RM', 'O8RM', 'O9RM', 'OARM', 'OMRM', 'ONRM', 'OORM', 'OPRM', 'OQRM', 'ORRM', 'OSRM', 'OTRM', 'OURM', 'OVRM', 'OWRM', 'OXRM', 'OYRM', 'OZRM', 'P0RM', 'P1RM', 'P2RM', 'P3RM', 'P4RM', 'P5RM', 'P6RM', 'P9RM', 'QRRM', 'R2RM', 'R5RM', 'R6RM', 'RMCS', 'S9RM', 'SARM', 'T0RM', 'T1RM', 'T2RM', 'T3RM', 'T4RM', 'T5RM', 'T6RM', 'T7RM', 'T8RM', 'T9RM', 'TARM', 'TBRM', 'TCRM', 'TDRM', 'TERM', 'TEST', 'THRM', 'TLRM', 'TWRM', 'TZRM', 'U0RM', 'U1RM', 'U2RM', 'U3RM', 'U4RM', 'U5RM', 'U6RM', 'U7RM', 'U8RM', 'U9RM', 'UARM', 'UBRM', 'UCRM', 'UDRM', 'UERM', 'UFRM', 'UGRM', 'UHRM', 'UIRM', 'UJRM', 'UKRM', 'ULRM', 'UMRM', 'UNRM', 'UORM', 'UPRM', 'UQRM', 'URRM', 'UTRM', 'UURM', 'UVRM', 'UWRM', 'UXRM', 'UYRM', 'UZRM', 'V0RM', 'V1RM', 'V2RM', 'V3RM', 'V4RM', 'V5RM', 'V6RM', 'V7RM', 'V8RM', 'V9RM', 'VARM', 'VBRM', 'VCRM', 'VDRM', 'VERM', 'VFRM', 'VGRM', 'VHRM', 'VIRM', 'VJRM', 'VKRM', 'VLRM', 'VMRM', 'VNRM', 'VORM', 'VPRM', 'VQRM', 'VRRM', 'VSRM', 'VTRM', 'VURM', 'VVRM', 'VWRM', 'VXRM', 'VYRM', 'VZRM', 'W0RM', 'W1RM', 'W2RM', 'W3RM', 'W4RM', 'W5RM', 'W6RM', 'W7RM', 'W8RM', 'W9RM', 'WARM', 'WBRM', 'WCRM', 'WDRM', 'WERM', 'WFRM', 'WGRM', 'WHRM', 'WIRM', 'WJRM', 'WKRM', 'WLRM', 'WMRM', 'WNRM', 'WORM', 'WPRM', 'WQRM', 'WRRM', 'WSRM', 'WTRM', 'WURM', 'WVRM', 'WWRM', 'WXRM', 'WYRM', 'WZRM', 'X0RM', 'X1RM', 'X2RM', 'X4RM', 'X5RM', 'X6RM', 'X7RM', 'X8RM', 'X9RM', 'XARM', 'XBRM', 'XCRM', 'XDRM', 'XERM', 'XFRM', 'XGRM', 'XHRM', 'XIRM', 'XJRM', 'XKRM', 'XLRM', 'XMRM', 'XNRM', 'XORM', 'XPRM', 'XQRM', 'XRRM', 'XSRM', 'XTRM', 'XURM', 'XVRM', 'XWRM', 'XXRM', 'XYRM', 'XZRM', 'Y0RM', 'Y1RM', 'Y2RM', 'Y3RM', 'Y4RM', 'Y5RM', 'Y6RM', 'Y7RM', 'Y8RM', 'Y9RM', 'YARM', 'YBRM', 'YCRM', 'YDRM', 'YERM', 'YFRM', 'YGRM', 'YHRM', 'YIRM', 'YJRM', 'YKRM', 'YMRM', 'YNRM', 'YORM', 'YPRM', 'YQRM', 'YRRM', 'YSRM', 'YTRM', 'YURM', 'YVRM', 'YWRM', 'YXRM', 'YYRM', 'YZRM', 'Z0RM', 'Z1RM', 'Z2RM', 'Z3RM', 'Z4RM', 'Z5RM', 'Z6RM', 'Z7RM', 'Z8RM', 'Z9RM', 'ZARM', 'ZBRM', 'ZCRM', 'ZDRM', 'ZERM', 'ZFRM', 'ZGRM', 'ZHRM', 'ZIRM', 'ZJRM', 'ZKRM', 'ZLRM', 'ZMRM', 'ZNRM', 'ZORM', 'ZPRM', 'ZQRM', 'ZR00', 'ZR01', 'ZR10', 'ZR11', 'ZR12', 'ZR20', 'ZR21', 'ZR30', 'ZR40', 'ZR50', 'ZR51', 'ZR60', 'ZR70', 'ZR80', 'ZRA0', 'ZRA1', 'ZRA2', 'ZRI0', 'ZRRM', 'ZRS0', 'ZRS1', 'ZRS2', 'ZRS3', 'ZSRM', 'ZTRM', 'ZURM', 'ZVRM', 'ZWRM', 'ZXRM', 'ZYRM', 'ZZRM'
)
MANUAL_ALIASES['luunarise2'] = {'B6RU': 'B6RM', 'ZR90': 'S9RM', '200I': 'A8RM', '400I': 'A0RM', '800I': 'A1RM', 'COOL': 'QRRM'}
MODEL_CHOICES['powercool'] = (
    '6BRM', '6CRM', '6DRM', '6ERM', '6FRM', '6HRM', 'A0RM', 'A1RM', 'A2RM', 'A3RM', 'A6RM', 'A7RM', 'A8RM', 'A9RM', 'AARM', 'ABRM', 'ACRM', 'ADRM', 'AERM', 'AFRM', 'AGRM', 'AHRM', 'AIRM', 'AJRM', 'AKRM', 'ALRM', 'AMRM', 'ANRM', 'AORM', 'APRM', 'AQRM', 'ARRM', 'ASRM', 'ATRM', 'AURM', 'AVRM', 'AWRM', 'AXRM', 'AYRM', 'AZRM', 'B0RM', 'B1RM', 'B2RM', 'B3RM', 'B4RM', 'B5RM', 'B6RM', 'B7RM', 'B8RM', 'B8TT', 'B9RM', 'B9TT', 'BARM', 'BBRM', 'BCRM', 'BDRM', 'BERM', 'BFRM', 'BGRM', 'BHRM', 'BIRM', 'BJRM', 'BKRM', 'BLRM', 'BMRM', 'BNRM', 'BORM', 'BPRM', 'BQRM', 'BRRM', 'BSRM', 'BTRM', 'BURM', 'BVRM', 'BWRM', 'BXRM', 'BYRM', 'BZRM', 'C0RM', 'C1RM', 'C2RM', 'C3RM', 'C4RM', 'C5RM', 'C6RM', 'C7RM', 'C8RM', 'C9RM', 'CARM', 'CBRM', 'CCRM', 'CDRM', 'CERM', 'CGRM', 'CHRM', 'CIRM', 'CJRM', 'CKRM', 'CLRM', 'CMRM', 'CNRM', 'CORM', 'CPRM', 'CQRM', 'CRRM', 'CSRM', 'CTRM', 'CURM', 'CVRM', 'CWRM', 'CXRM', 'CYRM', 'CZRM', 'D0RM', 'D1RM', 'D2RM', 'D3RM', 'D4RM', 'D5RM', 'D6RM', 'D7RM', 'D8RM', 'D9RM', 'DARM', 'DBRM', 'DCRM', 'DDRM', 'DERM', 'DFRM', 'DGRM', 'DHRM', 'DIRM', 'DJRM', 'DKRM', 'DLRM', 'DMRM', 'DNRM', 'DPRM', 'DQRM', 'DRRM', 'DSRM', 'DTRM', 'DURM', 'DVRM', 'DWRM', 'DXRM', 'DYRM', 'DZRM', 'E0RM', 'E1RM', 'E2RM', 'E3RM', 'E4RM', 'E5RM', 'E6RM', 'E7RM', 'E8RM', 'E9RM', 'ECRM', 'EDRM', 'EFRM', 'EGRM', 'EIRM', 'EJRM', 'EKRM', 'EMRM', 'ENRM', 'EORM', 'EPRM', 'EQRM', 'ERRM', 'ESRM', 'ETRM', 'EURM', 'EVRM', 'EWRM', 'EXRM', 'EYRM', 'EZRM', 'F0RM', 'F1RM', 'F2RM', 'F3RM', 'F4RM', 'F5RM', 'F6RM', 'F7RM', 'F8RM', 'F9RM', 'FARM', 'FBRM', 'FCRM', 'FDRM', 'FERM', 'FFRM', 'FGRM', 'FHRM', 'FIRM', 'FJRM', 'FKRM', 'FLRM', 'FMRM', 'FNRM', 'FPRM', 'FQRM', 'FRRM', 'FSRM', 'FTRM', 'FURM', 'FVRM', 'FWRM', 'FXRM', 'FYRM', 'FZRM', 'G2RM', 'G3RM', 'G4RM', 'G5RM', 'G6RM', 'G7RM', 'G8RM', 'G9RM', 'GARM', 'GBRM', 'GCRM', 'GDRM', 'GERM', 'GFRM', 'GGRM', 'GHRM', 'GJRM', 'GKRM', 'GMRM', 'GNRM', 'GORM', 'GPRM', 'GRRM', 'GSRM', 'GTRM', 'GURM', 'GVRM', 'GWRM', 'GXRM', 'GYRM', 'GZRM', 'H2RM', 'H3RM', 'H5RM', 'H6RM', 'H7RM', 'H8RM', 'H9RM', 'I0RM', 'I1RM', 'I2RM', 'I3RM', 'I4RM', 'I5RM', 'I6RM', 'I7RM', 'I8RM', 'I9RM', 'IARM', 'IBRM', 'ICRM', 'IDRM', 'IERM', 'IFRM', 'IGRM', 'IHRM', 'IIRM', 'IJRM', 'IKRM', 'ILRM', 'IMRM', 'INRM', 'IORM', 'IPRM', 'IQRM', 'IRRM', 'ISRM', 'M3RM', 'M4RM', 'M5RM', 'M6RM', 'M7RM', 'M9RM', 'MARM', 'MLRM', 'MMRM', 'MRRM', 'O0RM', 'O1RM', 'O2RM', 'O3RM', 'O4RM', 'O5RM', 'O6RM', 'O7RM', 'O8RM', 'O9RM', 'OARM', 'OMRM', 'ONRM', 'OORM', 'OPRM', 'OQRM', 'ORRM', 'OSRM', 'OTRM', 'OURM', 'OVRM', 'OWRM', 'OXRM', 'OYRM', 'OZRM', 'P0RM', 'P1RM', 'P2RM', 'P3RM', 'P4RM', 'P5RM', 'P6RM', 'P9RM', 'QRRM', 'R2RM', 'R5RM', 'R6RM', 'RMCS', 'S9RM', 'SARM', 'T0RM', 'T1RM', 'T2RM', 'T3RM', 'T4RM', 'T5RM', 'T6RM', 'T7RM', 'T8RM', 'T9RM', 'TARM', 'TBRM', 'TCRM', 'TDRM', 'TERM', 'TEST', 'THRM', 'TLRM', 'TWRM', 'TZRM', 'U0RM', 'U1RM', 'U2RM', 'U3RM', 'U4RM', 'U5RM', 'U6RM', 'U7RM', 'U8RM', 'U9RM', 'UARM', 'UBRM', 'UCRM', 'UDRM', 'UERM', 'UFRM', 'UGRM', 'UHRM', 'UIRM', 'UJRM', 'UKRM', 'ULRM', 'UMRM', 'UNRM', 'UORM', 'UPRM', 'UQRM', 'URRM', 'UTRM', 'UURM', 'UVRM', 'UWRM', 'UXRM', 'UYRM', 'UZRM', 'V0RM', 'V1RM', 'V2RM', 'V3RM', 'V4RM', 'V5RM', 'V6RM', 'V7RM', 'V8RM', 'V9RM', 'VARM', 'VBRM', 'VCRM', 'VDRM', 'VERM', 'VFRM', 'VGRM', 'VHRM', 'VIRM', 'VJRM', 'VKRM', 'VLRM', 'VMRM', 'VNRM', 'VORM', 'VPRM', 'VQRM', 'VRRM', 'VSRM', 'VTRM', 'VURM', 'VVRM', 'VWRM', 'VXRM', 'VYRM', 'VZRM', 'W0RM', 'W1RM', 'W2RM', 'W3RM', 'W4RM', 'W5RM', 'W6RM', 'W7RM', 'W8RM', 'W9RM', 'WARM', 'WBRM', 'WCRM', 'WDRM', 'WERM', 'WFRM', 'WGRM', 'WHRM', 'WIRM', 'WJRM', 'WKRM', 'WLRM', 'WMRM', 'WNRM', 'WORM', 'WPRM', 'WQRM', 'WRRM', 'WSRM', 'WTRM', 'WURM', 'WVRM', 'WWRM', 'WXRM', 'WYRM', 'WZRM', 'X0RM', 'X1RM', 'X2RM', 'X4RM', 'X5RM', 'X6RM', 'X7RM', 'X8RM', 'X9RM', 'XARM', 'XBRM', 'XCRM', 'XDRM', 'XERM', 'XFRM', 'XGRM', 'XHRM', 'XIRM', 'XJRM', 'XKRM', 'XLRM', 'XMRM', 'XNRM', 'XORM', 'XPRM', 'XQRM', 'XRRM', 'XSRM', 'XTRM', 'XURM', 'XVRM', 'XWRM', 'XXRM', 'XYRM', 'XZRM', 'Y0RM', 'Y1RM', 'Y2RM', 'Y3RM', 'Y4RM', 'Y5RM', 'Y6RM', 'Y7RM', 'Y8RM', 'Y9RM', 'YARM', 'YBRM', 'YCRM', 'YDRM', 'YERM', 'YFRM', 'YGRM', 'YHRM', 'YIRM', 'YJRM', 'YKRM', 'YMRM', 'YNRM', 'YORM', 'YPRM', 'YQRM', 'YRRM', 'YSRM', 'YTRM', 'YURM', 'YVRM', 'YWRM', 'YXRM', 'YYRM', 'YZRM', 'Z0RM', 'Z1RM', 'Z2RM', 'Z3RM', 'Z4RM', 'Z5RM', 'Z6RM', 'Z7RM', 'Z8RM', 'Z9RM', 'ZARM', 'ZBRM', 'ZCRM', 'ZDRM', 'ZERM', 'ZFRM', 'ZGRM', 'ZHRM', 'ZIRM', 'ZJRM', 'ZKRM', 'ZLRM', 'ZMRM', 'ZNRM', 'ZORM', 'ZPRM', 'ZQRM', 'ZR00', 'ZR01', 'ZR10', 'ZR11', 'ZR12', 'ZR20', 'ZR21', 'ZR30', 'ZR40', 'ZR50', 'ZR51', 'ZR60', 'ZR70', 'ZR80', 'ZRA0', 'ZRA1', 'ZRA2', 'ZRI0', 'ZRRM', 'ZRS0', 'ZRS1', 'ZRS2', 'ZRS3', 'ZSRM', 'ZTRM', 'ZURM', 'ZVRM', 'ZWRM', 'ZXRM', 'ZYRM', 'ZZRM'
)
MANUAL_ALIASES['powercool'] = {'B6RU': 'B6RM', 'ZR90': 'S9RM', '200I': 'A8RM', '400I': 'A0RM', '800I': 'A1RM', 'COOL': 'QRRM'}

MODEL_CHOICES[maxprime.APP] = maxprime.LAYOUTS
MANUAL_ALIASES[maxprime.APP] = maxprime.MANUAL_ALIASES
LAYOUT_PICKER_CHOICES[maxprime.APP] = {
    f"{menu}:{layout}": layout for menu, layouts in maxprime.NAVIGATION.items() for layout in layouts
}

# The four resource apps share one identical layout/alias domain.
MODEL_CHOICES["baseremote"] = baseremote.LAYOUTS
MANUAL_ALIASES["baseremote"] = {key: value for key, value in baseremote.ALIASES.items() if len(key) == 4}

for _app in APPS:
    MODEL_CHOICES[_app] = LAYOUTS
    MANUAL_ALIASES[_app] = {key: value for key, value in ALIASES.items() if len(key) == 4}


MODEL_CHOICES["sleepfunction"] = SLEEPFUNCTION_LAYOUTS
MANUAL_ALIASES["sleepfunction"] = {key: value for key, value in SLEEPFUNCTION_ALIASES.items() if len(key) == 4}

MODEL_CHOICES["lp2"] = LP2_LAYOUTS
MANUAL_ALIASES["lp2"] = {key: value for key, value in LP2_ALIASES.items() if len(key) == 4}
LAYOUT_PICKER_CHOICES["lp2"] = {"ZRS3:APRM": "APRM", "ZRS3:AQRM": "AQRM"}

# BedSmart owns its package-local layouts and manual aliases.

MODEL_CHOICES["bedsmart"] = BEDSMART_LAYOUTS
MANUAL_ALIASES["bedsmart"] = {k: v for k, v in BEDSMART_ALIASES.items() if len(k) == 4}
LAYOUT_PICKER_CHOICES["bedsmart"] = {
    f"{menu}:{layout}": layout
    for menu, layouts in BEDSMART_NAVIGATION.items()
    for layout in layouts
}

# Jerome's power base has its own complete, frozen resource domain.
MODEL_CHOICES['jerome2'] = JEROME_LAYOUTS
MANUAL_ALIASES['jerome2'] = {key: value for key, value in JEROME_ALIASES.items() if not key.startswith("L&P") and value not in JEROME_EXCLUDED}


MODEL_CHOICES[dreamlab.APP] = tuple(sorted((*dreamlab.LAYOUTS, "6HRM", "QRRM", *dreamlab.LAYOUT_PICKERS)))
MANUAL_ALIASES[dreamlab.APP] = {
    name: target for name, target in dreamlab.ALIASES.items()
    if len(name) == 4 and target in dreamlab.LAYOUTS
}
LAYOUT_PICKER_CHOICES[dreamlab.APP] = {
    key: value for choices in dreamlab.LAYOUT_PICKERS.values() for key, value in choices.items()
}


MODEL_CHOICES[homezone.APP] = homezone.LAYOUTS
MANUAL_ALIASES[homezone.APP] = {k: v for k, v in homezone.ALIASES.items() if len(k) == 4}
LAYOUT_PICKER_CHOICES[homezone.APP] = {
    f"{menu}:{layout}": layout for menu, layouts in homezone.NAVIGATION.items() for layout in layouts
}


# Dynasty DM9000 1.0.4; catalog converted from
# all 558 pinned resource XML files. No generator is checked in.
# fmt: off
MODEL_CHOICES["dynasty"] = (
    '6BRM', '6CRM', '6DRM', '6ERM', '6FRM', '6HRM', 'A0RM', 'A1RM', 'A2RM', 'A3RM',
    'A6RM', 'A7RM', 'A8RM', 'A9RM', 'AARM', 'ABRM', 'ACRM', 'ADRM', 'AERM', 'AFRM',
    'AGRM', 'AHRM', 'AIRM', 'AJRM', 'AKRM', 'ALRM', 'AMRM', 'ANRM', 'AORM', 'APRM',
    'AQRM', 'ARRM', 'ASRM', 'ATRM', 'AURM', 'AVRM', 'AWRM', 'AXRM', 'AYRM', 'AZRM',
    'B0RM', 'B1RM', 'B2RM', 'B3RM', 'B4RM', 'B5RM', 'B6RM', 'B7RM', 'B8RM', 'B8TT',
    'B9RM', 'B9TT', 'BARM', 'BBRM', 'BCRM', 'BDRM', 'BERM', 'BFRM', 'BGRM', 'BHRM',
    'BIRM', 'BJRM', 'BKRM', 'BLRM', 'BMRM', 'BNRM', 'BORM', 'BPRM', 'BQRM', 'BRRM',
    'BSRM', 'BTRM', 'BURM', 'BVRM', 'BWRM', 'BXRM', 'BYRM', 'BZRM', 'C0RM', 'C1RM',
    'C2RM', 'C3RM', 'C4RM', 'C5RM', 'C6RM', 'C7RM', 'C8RM', 'C9RM', 'CARM', 'CBRM',
    'CCRM', 'CDRM', 'CERM', 'CGRM', 'CHRM', 'CIRM', 'CJRM', 'CKRM', 'CLRM', 'CMRM',
    'CNRM', 'CORM', 'CPRM', 'CQRM', 'CRRM', 'CSRM', 'CTRM', 'CURM', 'CVRM', 'CWRM',
    'CXRM', 'CYRM', 'CZRM', 'D0RM', 'D1RM', 'D2RM', 'D3RM', 'D4RM', 'D5RM', 'D6RM',
    'D7RM', 'D8RM', 'D9RM', 'DARM', 'DBRM', 'DCRM', 'DDRM', 'DERM', 'DFRM', 'DGRM',
    'DHRM', 'DIRM', 'DJRM', 'DKRM', 'DLRM', 'DMRM', 'DNRM', 'DPRM', 'DQRM', 'DRRM',
    'DSRM', 'DTRM', 'DURM', 'DVRM', 'DWRM', 'DXRM', 'DYRM', 'DZRM', 'E0RM', 'E1RM',
    'E2RM', 'E3RM', 'E4RM', 'E5RM', 'E6RM', 'E7RM', 'E8RM', 'E9RM', 'ECRM', 'EDRM',
    'EFRM', 'EGRM', 'EIRM', 'EJRM', 'EKRM', 'EMRM', 'ENRM', 'EORM', 'EPRM', 'EQRM',
    'ERRM', 'ESRM', 'ETRM', 'EURM', 'EVRM', 'EWRM', 'EXRM', 'EYRM', 'EZRM', 'F0RM',
    'F1RM', 'F2RM', 'F3RM', 'F4RM', 'F5RM', 'F6RM', 'F7RM', 'F8RM', 'F9RM', 'FARM',
    'FBRM', 'FCRM', 'FDRM', 'FERM', 'FFRM', 'FGRM', 'FHRM', 'FIRM', 'FJRM', 'FKRM',
    'FLRM', 'FMRM', 'FNRM', 'FPRM', 'FQRM', 'FRRM', 'FSRM', 'FTRM', 'FURM', 'FVRM',
    'FWRM', 'FXRM', 'FYRM', 'FZRM', 'G2RM', 'G3RM', 'G4RM', 'G5RM', 'G6RM', 'G7RM',
    'G8RM', 'G9RM', 'GMRM', 'GVRM', 'I0RM', 'I1RM', 'I2RM', 'I3RM', 'I4RM', 'I5RM',
    'I6RM', 'I7RM', 'I8RM', 'I9RM', 'IARM', 'IBRM', 'ICRM', 'IDRM', 'IERM', 'IFRM',
    'IGRM', 'IHRM', 'IIRM', 'IJRM', 'IKRM', 'ILRM', 'IMRM', 'INRM', 'IORM', 'IPRM',
    'IQRM', 'IRRM', 'ISRM', 'M3RM', 'M4RM', 'M5RM', 'M6RM', 'M7RM', 'M9RM', 'MARM',
    'MLRM', 'MMRM', 'MRRM', 'O0RM', 'O1RM', 'O2RM', 'O3RM', 'O4RM', 'O5RM', 'O6RM',
    'O7RM', 'O8RM', 'O9RM', 'OARM', 'OMRM', 'ONRM', 'OORM', 'OPRM', 'OQRM', 'ORRM',
    'OSRM', 'OTRM', 'OURM', 'OVRM', 'OWRM', 'OXRM', 'OYRM', 'OZRM', 'P0RM', 'P1RM',
    'P2RM', 'P3RM', 'P4RM', 'P5RM', 'P6RM', 'P9RM', 'QRRM', 'R2RM', 'R5RM', 'R6RM',
    'RMCS', 'S9RM', 'SARM', 'T0RM', 'T1RM', 'T2RM', 'T3RM', 'T4RM', 'T5RM', 'T6RM',
    'T7RM', 'T8RM', 'T9RM', 'TARM', 'TBRM', 'TCRM', 'TDRM', 'TERM', 'TEST', 'THRM',
    'TLRM', 'TWRM', 'TZRM', 'U0RM', 'U1RM', 'U2RM', 'U3RM', 'U4RM', 'U5RM', 'U6RM',
    'U7RM', 'U8RM', 'U9RM', 'UARM', 'UBRM', 'UCRM', 'UDRM', 'UERM', 'UFRM', 'UGRM',
    'UHRM', 'UIRM', 'UJRM', 'UKRM', 'ULRM', 'UMRM', 'UNRM', 'UORM', 'UPRM', 'UQRM',
    'URRM', 'UTRM', 'UURM', 'UVRM', 'UWRM', 'UXRM', 'UYRM', 'UZRM', 'V0RM', 'V1RM',
    'V2RM', 'V3RM', 'V4RM', 'V5RM', 'V6RM', 'V7RM', 'V8RM', 'V9RM', 'VARM', 'VBRM',
    'VCRM', 'VDRM', 'VERM', 'VFRM', 'VGRM', 'VHRM', 'VIRM', 'VJRM', 'VKRM', 'VLRM',
    'VMRM', 'VNRM', 'VORM', 'VPRM', 'VQRM', 'VRRM', 'VSRM', 'VTRM', 'VURM', 'VVRM',
    'VWRM', 'VXRM', 'VYRM', 'VZRM', 'W0RM', 'W1RM', 'W2RM', 'W3RM', 'W4RM', 'W5RM',
    'W6RM', 'W7RM', 'W8RM', 'W9RM', 'WARM', 'WBRM', 'WCRM', 'WDRM', 'WERM', 'WFRM',
    'WGRM', 'WHRM', 'WIRM', 'WJRM', 'WKRM', 'WLRM', 'WMRM', 'WNRM', 'WORM', 'WPRM',
    'WQRM', 'WRRM', 'WSRM', 'WTRM', 'WURM', 'WVRM', 'WWRM', 'WXRM', 'WYRM', 'WZRM',
    'X0RM', 'X1RM', 'X2RM', 'X4RM', 'X5RM', 'X6RM', 'X7RM', 'X8RM', 'X9RM', 'XARM',
    'XBRM', 'XCRM', 'XDRM', 'XERM', 'XFRM', 'XGRM', 'XHRM', 'XIRM', 'XJRM', 'XKRM',
    'XLRM', 'XMRM', 'XNRM', 'XORM', 'XPRM', 'XQRM', 'XRRM', 'XSRM', 'XTRM', 'XURM',
    'XVRM', 'XWRM', 'XXRM', 'XYRM', 'XZRM', 'Y0RM', 'Y1RM', 'Y2RM', 'Y3RM', 'Y4RM',
    'Y5RM', 'Y6RM', 'Y7RM', 'Y8RM', 'Y9RM', 'YARM', 'YBRM', 'YCRM', 'YDRM', 'YERM',
    'YFRM', 'YGRM', 'YHRM', 'YIRM', 'YJRM', 'YKRM', 'YMRM', 'YNRM', 'YORM', 'YPRM',
    'YQRM', 'YRRM', 'YSRM', 'YTRM', 'YURM', 'YVRM', 'YWRM', 'YXRM', 'YYRM', 'YZRM',
    'Z0RM', 'Z1RM', 'Z2RM', 'Z3RM', 'Z4RM', 'Z5RM', 'Z6RM', 'Z7RM', 'Z8RM', 'Z9RM',
    'ZARM', 'ZBRM', 'ZCRM', 'ZDRM', 'ZERM', 'ZFRM', 'ZGRM', 'ZHRM', 'ZIRM', 'ZJRM',
    'ZKRM', 'ZLRM', 'ZMRM', 'ZNRM', 'ZORM', 'ZPRM', 'ZQRM', 'ZR00', 'ZR01', 'ZR10',
    'ZR11', 'ZR12', 'ZR20', 'ZR21', 'ZR30', 'ZR40', 'ZR50', 'ZR51', 'ZR60', 'ZR70',
    'ZR80', 'ZRA0', 'ZRA1', 'ZRA2', 'ZRI0', 'ZRRM', 'ZRS0', 'ZRS1', 'ZRS2', 'ZRS3',
    'ZSRM', 'ZTRM', 'ZURM', 'ZVRM', 'ZWRM', 'ZXRM', 'ZYRM', 'ZZRM',
)
MANUAL_ALIASES["dynasty"] = {'B6RU': 'B6RM', 'ZR90': 'S9RM', '200I': 'A8RM', '400I': 'A0RM', '800I': 'A1RM', 'COOL': 'QRRM'}
# fmt: on

# Innova Control owns its complete package-local selection domain.

MODEL_CHOICES[innova_control.APP] = innova_control.LAYOUTS
MANUAL_ALIASES[innova_control.APP] = {k: v for k, v in innova_control.ALIASES.items() if len(k) == 4}
LAYOUT_PICKER_CHOICES[innova_control.APP] = {
    f"{menu}:{layout}": layout
    for menu, layouts in innova_control.NAVIGATION.items() for layout in layouts
}

MODEL_CHOICES[tss_remote.APP] = tss_remote.LAYOUTS
MODEL_CHOICES[axisdrive.APP] = axisdrive.LAYOUTS
MANUAL_ALIASES[axisdrive.APP] = axisdrive.MANUAL_ALIASES
MANUAL_ALIASES[tss_remote.APP] = {k: v for k, v in tss_remote.ALIASES.items() if len(k) == 4}
LAYOUT_PICKER_CHOICES[tss_remote.APP] = {f"{menu}:{layout}": layout for menu, layouts in tss_remote.NAVIGATION.items() for layout in layouts}

for _app in PAGE_APPS.values():
    MODEL_CHOICES[_app.key] = _app.layouts
    MANUAL_ALIASES[_app.key] = {k: v for k, v in _app.aliases.items() if len(k) == 4}
    LAYOUT_PICKER_CHOICES[_app.key] = {
        f"{menu}:{layout}": layout
        for menu, layouts in innova_control.NAVIGATION.items()
        if set(layouts) <= set(_app.layouts)
        for layout in layouts
    }
