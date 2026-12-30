"""A reproducible, solvable bonus adventure; no personal data or AI needed."""

from __future__ import annotations

from math import cos, pi, sin
from random import Random

from PIL import ImageDraw

from app.services.kids_menu import kids_text

GAME_COPY = {
    "kids_race": (("Піт-стоп", "Пит-стоп", "Pit stop"),
                  ("Допоможи гонщику дістатися фінішу.", "Помоги гонщику добраться до финиша.", "Help the racer reach the finish.")),
    "kids_space": (("Космічний маршрут", "Космический маршрут", "Space route"),
                   ("Проведи корабель до станції.", "Проведи корабль до станции.", "Guide the ship to the station.")),
    "kids_lab": (("Загадка лабораторії", "Загадка лаборатории", "Lab puzzle"),
                 ("Знайди шлях до формули смаку.", "Найди путь к формуле вкуса.", "Find the path to the flavor formula.")),
    "kids_dino": (("Стежка динозавра", "Тропа динозавра", "Dinosaur trail"),
                  ("Проклади шлях до гнізда.", "Проложи путь к гнезду.", "Find a path to the nest.")),
    "kids_ocean": (("Підводна експедиція", "Подводная экспедиция", "Underwater expedition"),
                   ("Знайди шлях до скарбу.", "Найди путь к сокровищу.", "Find the path to the treasure.")),
    "kids_dragon": (("Драконячий політ", "Драконий полёт", "Dragon flight"),
                    ("Допоможи дракону знайти печеру.", "Помоги дракону найти пещеру.", "Help the dragon find its cave.")),
    "kids_heroes": (("Місія порятунку", "Миссия спасения", "Rescue mission"),
                     ("Знайди шлях до штабу героїв.", "Найди путь к штабу героев.", "Find the path to hero headquarters.")),
    "kids_mage": (("Чарівний лабіринт", "Волшебный лабиринт", "Magic maze"),
                  ("Знайди шлях до чарівної книги.", "Найди путь к волшебной книге.", "Find the path to the magic book.")),
}


# Each world has a distinct visual alphabet and its own creative mission.
QUESTS = {
    "kids_race": (("flag","bolt","wheel","star"),
                  ("Відкрий код гаража і здобудь кубок!", "Открой код гаража и завоюй кубок!", "Unlock the garage code and win the cup!"),
                  ("Намалюй емблему команди й вигадай її назву.", "Нарисуй эмблему команды и придумай её название.", "Draw your team's badge and invent its name.")),
    "kids_space": (("rocket","moon","star","diamond"),
                   ("Розблокуй шлюз і сплануй експедицію!", "Разблокируй шлюз и спланируй экспедицию!", "Unlock the airlock and plan your expedition!"),
                   ("Намалюй нову планету та дай їй ім’я.", "Нарисуй новую планету и дай ей имя.", "Draw a new planet and give it a name.")),
    "kids_lab": (("flask","drop","bolt","diamond"),
                 ("Розшифруй формулу смаку!", "Расшифруй формулу вкуса!", "Decode the flavor formula!"),
                 ("Вигадай назву нового літаючого десерту.", "Придумай название нового летающего десерта.", "Invent a name for a new flying dessert.")),
    "kids_dino": (("leaf","egg","star","diamond"),
                  ("Знайди секретний код загубленого гнізда!", "Найди секретный код потерянного гнезда!", "Find the lost nest's secret code!"),
                  ("Намалюй нового динозавра і назви його.", "Нарисуй нового динозавра и назови его.", "Draw a new dinosaur and name it.")),
    "kids_ocean": (("shell","drop","star","diamond"),
                   ("Відкрий скриню підводних скарбів!", "Открой сундук подводных сокровищ!", "Unlock the underwater treasure chest!"),
                   ("Намалюй скарб і вигадай назву ресторану.", "Нарисуй сокровище и придумай название ресторана.", "Draw a treasure and name your restaurant.")),
    "kids_dragon": (("flame","egg","shield","star"),
                    ("Відкрий ворота до школи драконів!", "Открой ворота школы драконов!", "Unlock the gate to the dragon school!"),
                    ("Намалюй свого дракона й придумай його силу.", "Нарисуй своего дракона и придумай его силу.", "Draw your dragon and invent its power.")),
    "kids_mage": (("book","moon","star","bolt"),
                  ("Розгадай чарівний пароль бібліотеки!", "Разгадай волшебный пароль библиотеки!", "Decode the library's magic password!"),
                  ("Намалюй чарівний знак і вигадай заклинання.", "Нарисуй волшебный знак и придумай заклинание.", "Draw a magic symbol and invent a spell.")),
    "kids_heroes": (("shield","bolt","star","rocket"),
                    ("Активуй штаб і склади геройську емблему!", "Активируй штаб и создай эмблему героя!", "Activate headquarters and create your hero badge!"),
                    ("Намалюй емблему своєї суперсили і назви її.", "Нарисуй эмблему своей суперсилы и назови её.", "Draw your superpower badge and name it.")),
}


def quest_data(theme, seed):
    """A deterministic unique code and an unambiguous pattern answer."""
    symbols=QUESTS[theme][0]
    rng=Random(seed)
    digits=rng.sample(range(1,10),4)
    key=dict(zip(symbols,digits,strict=True))
    coded=rng.sample(list(symbols),4)
    a,b,c=rng.sample(list(symbols),3)
    sequence=[a,b,a,c,a,b,a]
    choices=[a,b,c]
    rng.shuffle(choices)
    return key,coded,sequence,choices,c


def _glyph(draw, symbol, cx, cy, r, ink, accent):
    w=max(2,r//8)
    def polygon(points,fill=accent):
        draw.polygon([(cx+round(x*r),cy+round(y*r)) for x,y in points],fill=fill,outline=ink,width=w)
    if symbol=="star":
        polygon([(cos(-pi/2+i*pi/5)*(.44 if i%2 else 1),
                  sin(-pi/2+i*pi/5)*(.44 if i%2 else 1)) for i in range(10)])
    elif symbol=="bolt":
        polygon([(.12,-1),(-.65,.18),(-.12,.18),(-.25,1),(.78,-.22),(.19,-.22)])
    elif symbol=="diamond":
        polygon([(0,-.95),(.8,0),(0,.95),(-.8,0)])
    elif symbol=="flag":
        draw.line((cx-r//2,cy-r,cx-r//2,cy+r),fill=ink,width=w)
        polygon([(-.5,-1),(.85,-.75),(.85,.03),(-.5,-.22)])
        for j in range(2):
            draw.rectangle((cx-r//3+j*r//2,cy-r*2//3,cx-r//12+j*r//2,cy-r//3),fill=ink)
    elif symbol=="wheel":
        draw.ellipse((cx-r,cy-r,cx+r,cy+r),fill=ink)
        draw.ellipse((cx-r*.66,cy-r*.66,cx+r*.66,cy+r*.66),fill=accent)
        draw.ellipse((cx-r*.24,cy-r*.24,cx+r*.24,cy+r*.24),fill=ink)
    elif symbol=="moon":
        draw.ellipse((cx-r,cy-r,cx+r,cy+r),fill=accent,outline=ink,width=w)
        draw.ellipse((cx-r*.15,cy-r*1.15,cx+r*1.2,cy+r*.3),fill="#f6edd8")
    elif symbol=="rocket":
        polygon([(0,-1),(.45,-.25),(.35,.55),(-.35,.55),(-.45,-.25)])
        polygon([(-.35,.2),(-.7,.72),(-.35,.55)],ink)
        polygon([(.35,.2),(.7,.72),(.35,.55)],ink)
        draw.ellipse((cx-r*.21,cy-r*.37,cx+r*.21,cy+r*.05),fill=ink)
    elif symbol=="flask":
        polygon([(-.24,-.95),(.24,-.95),(.24,-.1),(.8,.82),(-.8,.82),(-.24,-.1)])
        draw.line((cx-r*.48,cy+r*.35,cx+r*.48,cy+r*.35),fill=ink,width=w)
    elif symbol in {"drop","egg"}:
        if symbol=="drop":
            polygon([(0,-1),(.57,-.15),(.7,.4),(.42,.85),(-.42,.85),(-.7,.4),(-.57,-.15)])
        else:
            draw.ellipse((cx-r*.66,cy-r,cx+r*.66,cy+r),fill=accent,outline=ink,width=w)
    elif symbol=="leaf":
        polygon([(0,-1),(.78,-.35),(.60,.55),(0,1),(-.6,.55),(-.78,-.35)])
        draw.line((cx,cy-r*.7,cx,cy+r*.7),fill=ink,width=w)
    elif symbol=="shell":
        polygon([(-.34,.8),(-.95,.12),(-.64,-.62),(0,-1),(.64,-.62),(.95,.12),(.34,.8)])
        for x in (-.6,0,.6):
            draw.line((cx,cy+r*.65,cx+r*x,cy-r*.50),fill=ink,width=w)
    elif symbol=="flame":
        polygon([(0,-1),(.65,-.1),(.65,.5),(.2,1),(-.5,.75),(-.75,.1),(-.4,-.5),(-.1,-.08)])
    elif symbol=="shield":
        polygon([(-.8,-.85),(.8,-.85),(.68,.42),(0,.93),(-.68,.42)])
        draw.line((cx,cy-r*.62,cx,cy+r*.63),fill=ink,width=w)
    else:
        polygon([(-1,-.75),(-.1,-.55),(0,.85),(.1,-.55),(1,-.75),(1,.75),(0,.95),(-1,.75)])
        draw.line((cx,cy-r*.5,cx,cy+r*.8),fill=ink,width=w)


def game_page(menu, size, art, theme):
    from app.render.kids_menu import WORLD_STAGE, _backdrop, _center, _font

    width,height=size
    lang=menu.customer.language
    dark,_,accent,metal=WORLD_STAGE[theme]
    heading,_=GAME_COPY[theme]
    _,task,creative=QUESTS[theme]
    page=_backdrop(art,size,theme,dark,accent)
    draw=ImageDraw.Draw(page)
    m=round(width*.065)
    gap=round(width*.022)
    wide=width>height
    name=getattr(menu,"kids_display_name",None)
    title=kids_text(lang,heading) if theme!="kids_mage" else kids_text(lang,("Таємна місія","Тайная миссия","Secret mission"))
    intro=kids_text(lang,task)
    if name:
        intro=f"{name}, {intro[:1].lower()}{intro[1:]}"
    _center(draw,title.upper(),(m,round(height*.03),round(width*.67),round(height*.13)),
            round(min(width*.063,height*.065)),"#FFF2D8",bold=True,complete=True)
    _center(draw,intro,(m,round(height*.14),round(width*.67),round(height*.23)),
            round(min(width*.034,height*.031)),"#FFF2D8",bold=True,complete=True)
    if wide:
        mid=(width-gap)//2
        panels=[(m,round(height*.28),mid,round(height*.67)),
                (mid+gap,round(height*.28),width-m,round(height*.67)),
                (m,round(height*.69),width-m,round(height*.91))]
    else:
        panels=[(m,round(height*.26),width-m,round(height*.47)),
                (m,round(height*.49),width-m,round(height*.69)),
                (m,round(height*.71),width-m,round(height*.91))]
    def text(box,words,scale=.09,bold=False):
        x0,y0,x1,y1=box
        font_size=max(15,round(min((x1-x0)*scale,(y1-y0)*.78)))
        _center(draw,words,box,font_size,dark,bold=bold,complete=True)
    def rel(box,x0,y0,x1,y1):
        a,b,c,d=box
        return tuple(round(v*((c-a) if j%2==0 else (d-b))+(a if j%2==0 else b))
                     for j,v in enumerate((x0,y0,x1,y1)))
    for box in panels:
        draw.rounded_rectangle(box,radius=max(10,gap),fill="#f6edd8",outline=metal,width=max(2,gap//8))
    key,coded,sequence,choices,_=quest_data(theme,sum(map(ord,theme))+int(getattr(menu,"id",0) or 0))
    box=panels[0]
    text(rel(box,.03,.035,.97,.20),kids_text(lang,("01 / СЕКРЕТНИЙ КОД","01 / СЕКРЕТНЫЙ КОД","01 / SECRET CODE")),.07,True)
    text(rel(box,.03,.19,.97,.33),kids_text(lang,("Знайди цифру для кожного знака.","Найди цифру для каждого знака.","Match each sign to a digit.")),.053)
    bw,bh=box[2]-box[0],box[3]-box[1]
    r=round(min(bw*.051,bh*.075))
    for i,(sym,num) in enumerate(key.items()):
        x=box[0]+round(bw*(.14+i*.24))
        y=box[1]+round(bh*.42)
        _glyph(draw,sym,x,y,r,dark,accent)
        draw.text((x,y+r+bh*.047),str(num),font=_font(round(bh*.073),True),fill=dark,anchor="mm")
    for i,sym in enumerate(coded):
        x=box[0]+round(bw*(.14+i*.24))
        y=box[1]+round(bh*.69)
        _glyph(draw,sym,x,y,r,dark,accent)
        draw.rounded_rectangle((x-r,y+r+bh*.018,x+r,y+r+bh*.125),radius=max(2,r//5),outline=dark,width=max(2,r//10))
    box=panels[1]
    text(rel(box,.03,.035,.97,.20),kids_text(lang,("02 / ЛОГІЧНИЙ ЗНАК","02 / ЛОГИЧЕСКИЙ ЗНАК","02 / LOGIC SIGN")),.07,True)
    text(rel(box,.03,.19,.97,.34),kids_text(lang,("Який знак буде далі? Обведи відповідь.","Какой знак будет дальше? Обведи ответ.","Which sign comes next? Circle it.")),.053)
    bw,bh=box[2]-box[0],box[3]-box[1]
    r=round(min(bw*.047,bh*.075))
    for i,sym in enumerate(sequence):
        x=box[0]+round(bw*(.065+i*.124))
        _glyph(draw,sym,x,box[1]+round(bh*.5),r,dark,accent)
    x=box[0]+round(bw*.933)
    draw.text((x,box[1]+round(bh*.5)),"?",fill=dark,font=_font(round(r*2),True),anchor="mm")
    for i,sym in enumerate(choices):
        x=box[0]+round(bw*(.20+i*.30))
        y=box[1]+round(bh*.78)
        draw.ellipse((x-r*1.5,y-r*1.5,x+r*1.5,y+r*1.5),outline=dark,width=max(2,r//10))
        _glyph(draw,sym,x,y,r,dark,accent)
    box=panels[2]
    text(rel(box,.03,.03,.97,.25),kids_text(lang,("03 / СТВОРИ СВОЄ","03 / СОЗДАЙ СВОЁ","03 / CREATE YOUR OWN")),.065,True)
    text(rel(box,.03,.25,.97,.48),kids_text(lang,creative),.053)
    a,b,c,d=rel(box,.06,.57,.94,.91)
    # Open drawing field with a writing line; deliberately no predetermined answer.
    draw.rounded_rectangle((a,b,c,d),radius=max(5,gap//2),outline=dark,width=max(2,gap//11))
    draw.line((a+(c-a)*.50,b+(d-b)*.72,c-gap//2,b+(d-b)*.72),fill=dark,width=max(1,gap//10))
    _center(draw,"OLGA VOLOSHENKO",(m,round(height*.95),width-m,round(height*.988)),
            round(min(width*.025,height*.024)),"#FFE2A0",bold=True,complete=True)
    return page
