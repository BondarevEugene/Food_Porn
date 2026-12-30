"""Artwork-specific physical table coordinates in the original scene.

Each pair is where a full dish silhouette can sit and the nearest label on
that illustrated furniture. These are hand-tuned to the actual scene, not
a uniform tile template. Portrait layouts use reusable 3D props instead.
"""

# The seven newer scenes have a little more empty floor than the garage.
SCENE_CROP = {"kids_race": 1.0, "kids_space": .91, "kids_lab": .91,
              "kids_dino": .91, "kids_ocean": .91, "kids_dragon": .91,
              "kids_mage": .91, "kids_heroes": .91, "kids_comic": 1.0, "kids_night": 1.0}

# Foreground centre, rear left, rear centre, rear right, lower left, lower right.
FIXTURES = {
    "kids_space": (
        ((.26,.46,.72,.64),(.31,.70,.68,.75)),
        ((.025,.20,.34,.48),(.06,.51,.33,.55)),
        ((.36,.175,.67,.42),(.39,.435,.65,.472)),
        ((.70,.24,.96,.47),(.72,.49,.96,.53)),
        ((.035,.555,.24,.66),(.035,.69,.24,.74)),
        ((.75,.54,.975,.665),(.75,.695,.975,.745)),
    ),
    "kids_lab": (
        ((.26,.45,.71,.625),(.31,.70,.68,.755)),
        ((.035,.20,.37,.458),(.055,.475,.33,.52)),
        ((.38,.18,.67,.375),(.40,.405,.66,.449)),
        ((.72,.23,.96,.432),(.73,.45,.96,.49)),
        ((.04,.53,.22,.649),(.04,.68,.22,.73)),
        ((.75,.53,.975,.653),(.75,.68,.975,.73)),
    ),
    "kids_dino": (
        ((.27,.45,.70,.645),(.30,.67,.67,.718)),
        ((.045,.20,.36,.461),(.06,.47,.34,.515)),
        ((.36,.18,.66,.363),(.38,.385,.64,.435)),
        ((.67,.23,.95,.449),(.68,.465,.95,.51)),
        ((.025,.53,.25,.651),(.03,.67,.24,.71)),
        ((.73,.525,.975,.645),(.74,.67,.975,.71)),
    ),
    "kids_ocean": (
        ((.24,.45,.74,.638),(.28,.69,.70,.74)),
        ((.03,.20,.36,.442),(.045,.465,.33,.513)),
        ((.39,.18,.66,.366),(.41,.392,.65,.436)),
        ((.68,.23,.96,.445),(.70,.468,.96,.515)),
        ((.025,.53,.23,.626),(.03,.65,.23,.70)),
        ((.75,.53,.98,.648),(.76,.67,.975,.72)),
    ),
    "kids_mage": (
        ((.30,.407,.70,.625),(.29,.67,.70,.72)),
        ((.042,.20,.37,.451),(.07,.469,.35,.515)),
        ((.40,.18,.67,.335),(.41,.36,.66,.405)),
        ((.72,.23,.95,.421),(.73,.445,.95,.489)),
        ((.025,.53,.23,.657),(.035,.68,.23,.73)),
        ((.76,.52,.98,.661),(.77,.68,.97,.732)),
    ),
    "kids_heroes": (
        ((.25,.45,.73,.643),(.30,.683,.70,.73)),
        ((.03,.20,.34,.48),(.05,.49,.33,.535)),
        ((.36,.18,.67,.415),(.37,.43,.65,.47)),
        ((.70,.23,.96,.475),(.72,.49,.96,.535)),
        ((.03,.55,.24,.66),(.045,.68,.24,.73)),
        ((.76,.55,.98,.66),(.77,.685,.97,.735)),
    ),
    # Dragon castle calibration tuned to the art's carved banquet tables.
    "kids_dragon": (
        ((.25,.45,.73,.64),(.30,.68,.70,.73)),
        ((.035,.20,.36,.46),(.05,.48,.34,.52)),
        ((.37,.18,.66,.39),(.39,.415,.65,.45)),
        ((.70,.23,.96,.46),(.72,.48,.96,.52)),
        ((.035,.535,.23,.65),(.04,.675,.23,.72)),
        ((.76,.535,.975,.65),(.77,.675,.97,.72)),
    ),
    "kids_comic": (
        ((.25,.53,.73,.752),(.30,.78,.70,.828)),
        ((.055,.20,.35,.505),(.075,.513,.34,.551)),
        ((.38,.18,.67,.444),(.40,.462,.65,.505)),
        ((.72,.23,.96,.493),(.73,.51,.96,.55)),
        ((.025,.56,.23,.68),(.04,.70,.22,.75)),
        ((.765,.56,.98,.677),(.78,.70,.975,.75)),
    ),
    "kids_night": (
        ((.27,.49,.73,.70),(.3,.75,.70,.79)),
        ((.065,.20,.30,.442),(.08,.47,.30,.515)),
        ((.38,.18,.68,.416),(.39,.44,.66,.476)),
        ((.75,.24,.95,.438),(.76,.465,.94,.505)),
        ((.035,.525,.23,.602),(.04,.65,.22,.703)),
        ((.775,.52,.98,.61),(.78,.65,.975,.71)),
    ),
}


def landscape_fixtures(theme, size, count):
    """Select visually useful physical tables; larger centerpiece for short menus."""
    selected={1:(0,),2:(0,1),3:(0,1,3),4:(0,1,2,3),5:(0,1,2,3,5),6:tuple(range(6))}[count]
    crop=SCENE_CROP[theme]
    result=[]
    for index in selected:
        food,label=FIXTURES[theme][index]
        if index==0:
            # The centre table's full surface is available, but must never
            # obscure the real captions on the three rear objects.
            x0,y0,x1,y1=food
            if count<=3:
                y0=.21 if count==1 else .28
            if 1 in selected:
                x0=max(x0,FIXTURES[theme][1][1][2]+.004)
            if 2 in selected:
                y0=max(y0,FIXTURES[theme][2][1][3]+.004)
            if 3 in selected:
                x1=min(x1,FIXTURES[theme][3][1][0]-.004)
            y1=min(y1+.012,label[1]-.012)
            food=(x0,y0,x1,y1)
        def px(box):
            return tuple(round(v*size[j%2]/(crop if j%2 else 1)) for j,v in enumerate(box))
        result.append((px(food),px(label)))
    return result
