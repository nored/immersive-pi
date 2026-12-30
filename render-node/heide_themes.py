"""How each of the eleven courses looks: colours of ground, air and light, and what grows there.

Bright on purpose, even at night: where projectors overlap, a dark picture shows their grey light.
"""
FARM = dict(
    # Ground: the plain colour, two that mix into it, dark spots, the verge, and the course with its wheel tracks.
    ground=(.55, .30, .50), bloom=(.70, .42, .62), grass=(.46, .52, .22), dark=(.36, .22, .33), verge=(.50, .55, .23),
    road=(.87, .74, .52), track=(.76, .61, .40), pale=(.95, .85, .66), much_grass=1.75,
    sky=((.82, .90, .95), (.25, .53, .86)), cloud=(1.0, .99, .97), clouds=.52, forest=((.50, .60, .62), (.30, .42, .33)),
    fog=(.80, .86, .90), mist=(45, 210, .8), light=(1, 1, 1),
    plants=((.62, .26, .58), (.74, .38, .66), (.52, .22, .52), (.80, .50, .72), (.45, .50, .20)), many=900, puddle=(.42, .34, .26))


def _theme(**change):
    return {**FARM, **change}


THEMES = (
    FARM,
    # Sheep meadow: fresh green with daisies and buttercups.
    _theme(ground=(.42, .60, .22), bloom=(.60, .72, .28), grass=(.36, .54, .20), dark=(.27, .40, .15), verge=(.58, .68, .30), road=(.84, .71, .50),
           plants=((.40, .60, .20), (.52, .70, .26), (.95, .93, .80), (.96, .84, .26), (.34, .52, .18)), forest=((.52, .64, .66), (.28, .46, .28))),
    # Pietzmoor: a plank path between dark pools in the morning mist.
    _theme(ground=(.50, .47, .26), bloom=(.66, .60, .34), grass=(.38, .46, .22), dark=(.27, .28, .18), verge=(.44, .48, .24), road=(.70, .58, .43), track=(.62, .50, .36),
           pale=(.78, .67, .52), sky=((.93, .92, .86), (.62, .76, .84)), clouds=.42, forest=((.72, .77, .74), (.50, .58, .50)), fog=(.88, .89, .85), mist=(16, 105, .92),
           plants=((.55, .52, .24), (.68, .60, .30), (.42, .48, .20), (.90, .88, .80), (.62, .36, .22)), pools=(.30, .42, .48), planks=True, puddle=(.30, .42, .48)),
    # Golden birches: October, leaves on the ground.
    _theme(ground=(.74, .52, .18), bloom=(.88, .46, .16), grass=(.58, .58, .22), dark=(.50, .30, .14), verge=(.66, .60, .24), road=(.82, .68, .48),
           sky=((.88, .92, .94), (.18, .46, .84)), clouds=.60, forest=((.62, .60, .48), (.62, .44, .20)), fog=(.90, .86, .76),
           plants=((.88, .50, .14), (.94, .70, .18), (.74, .32, .14), (.60, .56, .20), (.82, .60, .20))),
    # Totengrund: the valley in the evening sun.
    _theme(ground=(.60, .28, .42), bloom=(.80, .42, .50), grass=(.56, .48, .22), dark=(.40, .20, .32), verge=(.60, .52, .24), road=(.95, .72, .50), track=(.84, .58, .38),
           pale=(1.0, .84, .62), sky=((1.0, .80, .48), (.52, .42, .74)), cloud=(1.0, .72, .56), clouds=.48, forest=((.74, .52, .56), (.46, .30, .40)), fog=(.98, .78, .60),
           light=(1.12, .94, .82), plants=((.70, .28, .50), (.86, .42, .58), (.58, .22, .46), (.94, .56, .58), (.56, .48, .22)), sun=(212, .10, 2.0, (1.0, .97, .80))),
    # Potato fields: ridges to the horizon.
    _theme(ground=(.40, .56, .20), bloom=(.48, .64, .24), grass=(.36, .52, .18), dark=(.30, .42, .16), verge=(.62, .66, .28), road=(.86, .73, .52), ridges=(.56, .40, .25),
           sky=((.86, .92, .95), (.28, .58, .90)), plants=((.38, .58, .20), (.48, .68, .26), (.92, .90, .94), (.76, .62, .88), (.34, .50, .18)), forest=((.52, .62, .66), (.32, .48, .30))),
    # Bee garden: rape, clover and phacelia in flower.
    _theme(ground=(.86, .77, .20), bloom=(.92, .56, .70), grass=(.46, .64, .22), dark=(.60, .56, .18), verge=(.54, .68, .26), road=(.92, .81, .62), much_grass=1.6,
           plants=((.98, .86, .20), (.96, .52, .70), (.60, .50, .92), (.98, .96, .90), (.44, .62, .22)), forest=((.54, .64, .68), (.36, .52, .32))),
    # Pine forest: needles, moss and green light.
    _theme(ground=(.50, .40, .24), bloom=(.40, .54, .24), grass=(.36, .50, .22), dark=(.33, .26, .16), verge=(.44, .54, .24), road=(.80, .66, .48), track=(.70, .56, .38),
           sky=((.84, .92, .86), (.44, .68, .78)), clouds=.50, forest=((.50, .64, .56), (.22, .38, .28)), fog=(.78, .88, .80), mist=(35, 150, .85),
           plants=((.38, .56, .22), (.48, .64, .26), (.32, .46, .20), (.60, .40, .24), (.86, .26, .20)), puddle=(.40, .33, .24)),
    # Sand dunes: pale sand, dune grass, a darker trodden course.
    _theme(ground=(.93, .84, .62), bloom=(.98, .92, .76), grass=(.72, .72, .40), dark=(.80, .68, .46), verge=(.86, .78, .52), road=(.76, .61, .43), track=(.66, .51, .34),
           pale=(.84, .70, .52), much_grass=2.0, sky=((.90, .93, .92), (.24, .60, .88)), clouds=.62, forest=((.62, .68, .64), (.44, .52, .36)), fog=(.94, .91, .82),
           plants=((.74, .74, .38), (.62, .66, .32), (.84, .80, .50), (.54, .58, .28), (.76, .46, .66)), many=700),
    # Winter heath: snow and an icy course that answers late.
    _theme(ground=(.91, .94, .99), bloom=(.84, .89, .98), grass=(.96, .97, 1.0), dark=(.76, .82, .93), verge=(.98, .99, 1.0), road=(.63, .74, .88), track=(.52, .64, .80),
           pale=(.78, .87, .96), sky=((.93, .94, .97), (.56, .72, .90)), clouds=.46, forest=((.72, .78, .86), (.52, .62, .72)), fog=(.92, .94, .98), light=(.98, 1.0, 1.08),
           plants=((.94, .96, 1.0), (.86, .91, 1.0), (.98, .98, 1.0), (.74, .62, .74), (.80, .86, .95)), many=700),
    # Wilseder Berg: the highest hill of the heath in bright moonlight.
    _theme(ground=(.46, .36, .70), bloom=(.62, .46, .84), grass=(.32, .46, .62), dark=(.32, .26, .52), verge=(.40, .54, .70), road=(.78, .76, .92), track=(.64, .62, .82),
           pale=(.88, .87, 1.0), sky=((.62, .58, .86), (.18, .22, .56)), cloud=(.74, .74, .96), clouds=.60, forest=((.46, .44, .72), (.28, .28, .54)), fog=(.58, .56, .84),
           light=(.80, .82, 1.18), plants=((.60, .36, .80), (.74, .50, .92), (.48, .34, .74), (.36, .52, .66), (.84, .66, .98)), stars=700, sun=(24, .52, 2.6, (1.0, .99, .90)),
           puddle=(.30, .36, .66)),
)
