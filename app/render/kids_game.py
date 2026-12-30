"""A reproducible, solvable bonus adventure; no personal data or AI needed."""

from __future__ import annotations

from random import Random

from PIL import Image, ImageDraw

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


def maze_passages(cols: int, rows: int, seed: int) -> set[tuple[tuple[int,int],tuple[int,int]]]:
    """Depth-first spanning tree: every cell is reachable, one unique route."""
    rng = Random(seed)
    visited = {(0,0)}
    stack = [(0,0)]
    passages = set()
    while stack:
        x,y=stack[-1]
        neighbors=[(a,b) for a,b in ((x-1,y),(x+1,y),(x,y-1),(x,y+1))
                   if 0<=a<cols and 0<=b<rows and (a,b) not in visited]
        if not neighbors:
            stack.pop()
            continue
        target=rng.choice(neighbors)
        passages.add(tuple(sorted(((x,y),target))))
        visited.add(target)
        stack.append(target)
    return passages


def draw_maze(page: Image.Image, box, theme: str, *, horizontal: bool, seed: int) -> None:
    from app.render.kids_menu import WORLD_STAGE

    x0,y0,x1,y1=box
    cols,rows=(15,10) if horizontal else (10,12)
    cell=min((x1-x0)//cols,(y1-y0)//rows)
    x0=(x0+x1-cols*cell)//2
    y0=(y0+y1-rows*cell)//2
    x1,y1=x0+cols*cell,y0+rows*cell
    dark,_,rail,metal=WORLD_STAGE[theme]
    draw=ImageDraw.Draw(page)
    border=max(2,cell//13)
    draw.rounded_rectangle((x0-border*5,y0-border*5,x1+border*5,y1+border*5),
                           radius=cell//3,fill=dark,outline=metal,width=border)
    draw.rectangle((x0,y0,x1,y1),fill="#f5edd9")
    paths=maze_passages(cols,rows,seed)
    for y in range(rows):
        for x in range(cols):
            a=x0+x*cell
            b=y0+y*cell
            if y==0 and x!=0 or y>0 and tuple(sorted(((x,y),(x,y-1)))) not in paths:
                draw.line((a,b,a+cell,b),fill=dark,width=border)
            if x==0 or tuple(sorted(((x,y),(x-1,y)))) not in paths:
                draw.line((a,b,a,b+cell),fill=dark,width=border)
    draw.line((x1,y0,x1,y1),fill=dark,width=border)
    draw.line((x0,y1,x1-cell,y1),fill=dark,width=border)
    # Entry and exit are deliberately open, and explicitly marked.
    start_x,start_y=x0+cell//2,y0+cell//2
    r=cell//4
    draw.polygon([(start_x-r,start_y-r),(start_x-r,start_y+r),(start_x+r,start_y)],
                 fill=rail,outline=dark)
    finish_x,finish_y=x1-cell//2,y1-cell//2
    step=max(2,r//2)
    draw.line((finish_x-r,finish_y-r,finish_x-r,finish_y+r),fill=dark,width=border)
    for row in range(3):
        for col in range(4):
            a=finish_x-r+col*step
            b=finish_y-r+row*step
            draw.rectangle((a,b,a+step,b+step),fill=dark if (row+col)%2==0 else "white")


def game_page(menu, size, art, theme):
    from app.render.kids_menu import WORLD_STAGE, _backdrop, _center

    width,height=size
    lang=menu.customer.language
    dark,_,accent,_=WORLD_STAGE[theme]
    heading,task=GAME_COPY[theme]
    page=_backdrop(art,size,theme,dark,accent)
    draw=ImageDraw.Draw(page)
    m=round(width*.075)
    name=getattr(menu,"kids_display_name",None)
    title=kids_text(lang,heading)
    intro=kids_text(lang,task)
    if name:
        intro=f"{name}, {intro[:1].lower()}{intro[1:]}"
    _center(draw,title.upper(),(m,round(height*.035),round(width*.66),round(height*.13)),
            round(min(width*.068,height*.07)),"#FFF2D8",bold=True,complete=True)
    _center(draw,intro,(m,round(height*.14),round(width*.66),round(height*.235)),
            round(min(width*.034,height*.032)),"#FFF2D8",bold=True,complete=True)
    draw_maze(page,(m,round(height*.28),width-m,round(height*.84)),theme,
              horizontal=width>height,seed=sum(map(ord,theme))+int(getattr(menu,"id",0) or 0))
    instructions=kids_text(lang,("Почни зверху ліворуч. Фініш — унизу праворуч!",
                                  "Начни сверху слева. Финиш — внизу справа!",
                                  "Start at the top left. Finish at the bottom right!"))
    _center(draw,instructions,(m,round(height*.86),width-m,round(height*.925)),
            round(min(width*.035,height*.028)),"#FFF2D8",bold=True,complete=True)
    _center(draw,"OLGA VOLOSHENKO",(m,round(height*.95),width-m,round(height*.988)),
            round(min(width*.025,height*.024)),"#FFE2A0",bold=True,complete=True)
    return page
