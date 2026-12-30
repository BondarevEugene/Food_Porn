"""Nine-frame personalized graphic stories built from original fixed art.

The child is addressed as the hero's teammate. No image of the child is
collected or produced, and no additional paid image calls are required.
"""
from PIL import Image, ImageDraw, ImageOps

from app.services.kids_menu import ASSET_DIR, kids_text

COMIC_THEMES = {
    "kids_comic": (
        ("Сигнал над містом", "Сигнал над городом", "Signal over the city"),
        (
            ("Ти помічаєш дивний сигнал над містом.", "Ты замечаешь странный сигнал над городом.", "You spot a strange signal over the city."),
            ("Вартова кличе тебе до пульта. Ви тепер команда!", "Героиня зовёт тебя к пульту. Теперь вы команда!", "The Guardian invites you to the console. You're a team!"),
            ("На карті згасли три вогні. Починаємо пошук.", "На карте погасли три огня. Начинаем поиск.", "Three lights vanish from the map. Time to investigate."),
            ("Ти знаходиш короткий шлях на оглядовий майданчик.", "Ты находишь короткий путь на смотровую площадку.", "You find a shortcut to the observation deck."),
            ("Сигнал подає маленький робот. Він загубився!", "Сигнал подаёт маленький робот. Он потерялся!", "The signal is from a little lost robot!"),
            ("Ти помічаєш індикатор: йому не вистачає енергії.", "Ты замечаешь индикатор: ему не хватает энергии.", "You notice its power indicator is low."),
            ("Разом ви під'єднуєте зовнішній блок живлення.", "Вместе вы подключаете внешний блок питания.", "Together you connect its external power pack."),
            ("Робот прокидається. Над містом спалахують вогні!", "Робот просыпается. Над городом вспыхивают огни!", "The robot wakes up. The city lights glow!"),
            ("Місію виконано! Твоя суперсила — уважність і доброта.", "Миссия выполнена! Твоя суперсила — внимание и доброта.", "Mission complete! Your superpower is attention and kindness."),
        ),
    ),
    "kids_night": (
        ("Таємниця нічного міста", "Тайна ночного города", "Mystery of the night city"),
        (
            ("Над містом блимає незвичний сигнал.", "Над городом мигает необычный сигнал.", "An unusual signal flashes over the city."),
            ("Патрульний просить твоєї допомоги з картою.", "Патрульный просит твоей помощи с картой.", "The Patrol hero asks you to help with the map."),
            ("Ти помічаєш, що три ліхтарі блимають по черзі.", "Ты замечаешь: три фонаря мигают по очереди.", "You notice three lamps flashing in sequence."),
            ("Разом ви піднімаєтеся на безпечний оглядовий дах.", "Вместе вы поднимаетесь на безопасную смотровую крышу.", "Together you reach a safe rooftop viewing deck."),
            ("Перший вогник виявився лише відображенням!", "Первый огонёк оказался лишь отражением!", "The first light turns out to be a reflection!"),
            ("Ти бачиш маленький дрон, що застряг під навісом.", "Ты видишь маленький дрон, застрявший под навесом.", "You find a little drone stuck under an awning."),
            ("Патрульний допомагає дрону, а ти підказуєш шлях.", "Патрульный помогает дрону, а ты подсказываешь путь.", "The Patrol hero helps the drone; you guide the way."),
            ("Дрон повертається додому. Місто знову сяє!", "Дрон возвращается домой. Город снова сияет!", "The drone returns home. The city shines again!"),
            ("Місію виконано! Твоя суперсила — допитливість.", "Миссия выполнена! Твоя суперсила — любознательность.", "Mission complete! Your superpower is curiosity."),
        ),
    ),
    "kids_quantum": (
        ("Сад світла", "Сад света", "The garden of light"),
        (
            ("У міській оранжереї раптом згасає світло.", "В городской оранжерее внезапно гаснет свет.", "The city greenhouse suddenly goes dark."),
            ("Інженер запрошує тебе до командного центру.", "Инженер приглашает тебя в командный центр.", "The engineer invites you to mission control."),
            ("Ти порівнюєш показники на трьох екранах.", "Ты сравниваешь показания на трёх экранах.", "You compare the readings on three screens."),
            ("Один сигнал відрізняється. Ви знаходите підказку!", "Один сигнал отличается. Вы находите подсказку!", "One signal is different. You have a clue!"),
            ("На сонячну панель упав великий листок.", "На солнечную панель упал большой лист.", "A large leaf has fallen over a solar panel."),
            ("Ти пропонуєш безпечний спосіб прибрати перешкоду.", "Ты предлагаешь безопасный способ убрать препятствие.", "You suggest a safe way to clear the obstruction."),
            ("Інженер запускає маленького робота-помічника.", "Инженер запускает маленького робота-помощника.", "The engineer sends out a little helper robot."),
            ("Сонце повертає енергію. Сад знову сяє!", "Солнце возвращает энергию. Сад снова сияет!", "Sunlight restores the energy. The garden glows again!"),
            ("Місію виконано! Твоя суперсила — винахідливість.", "Миссия выполнена! Твоя суперсила — изобретательность.", "Mission complete! Your superpower is ingenuity."),
        ),
    ),
    "kids_sky": (
        ("Маяк у хмарах", "Маяк в облаках", "Beacon in the clouds"),
        (
            ("Над містом туман приховує повітряний маяк.", "Над городом туман скрывает воздушный маяк.", "Fog hides the aerial beacon above the city."),
            ("Льотчиця запрошує тебе на оглядовий майданчик.", "Лётчица приглашает тебя на смотровую площадку.", "The pilot invites you to the observation deck."),
            ("На екрані видно дирижабль, що шукає шлях.", "На экране виден дирижабль, который ищет путь.", "A friendly airship is looking for its route."),
            ("Ти знаходиш на карті вільний коридор.", "Ты находишь на карте свободный коридор.", "You find a clear corridor on the map."),
            ("Але старий маяк не видно крізь хмари!", "Но старый маяк не видно сквозь облака!", "But the old beacon is hidden in the clouds!"),
            ("Ти пропонуєш увімкнути додатковий сигнал.", "Ты предлагаешь включить дополнительный сигнал.", "You suggest switching on a backup signal."),
            ("Льотчиця вмикає світлову доріжку.", "Лётчица включает световую дорожку.", "The pilot turns on a guiding light trail."),
            ("Дирижабль безпечно причалює. Команда радіє!", "Дирижабль благополучно причаливает. Команда радуется!", "The airship docks safely. The team celebrates!"),
            ("Місію виконано! Твоя суперсила — кмітливість.", "Миссия выполнена! Твоя суперсила — находчивость.", "Mission complete! Your superpower is resourcefulness."),
        ),
    ),
    "kids_deep": (
        ("Таємниця коралового рифу", "Тайна кораллового рифа", "The reef's secret"),
        (
            ("У вікні підводної станції ти бачиш риф.", "В окне подводной станции ты видишь риф.", "You see the reef through the station window."),
            ("Вартовий показує тобі незвичний сигнал камери.", "Страж показывает тебе необычный сигнал камеры.", "The Guardian shows you an unusual camera signal."),
            ("Біля коралів черепаха не може виплисти.", "У кораллов черепаха не может выплыть.", "A turtle is having trouble swimming away."),
            ("Ви розглядаєте зображення й знаходите причину.", "Вы рассматриваете изображение и находите причину.", "You study the image to discover the cause."),
            ("Її шлях перекриває покинута сітка!", "Её путь перекрывает брошенная сетка!", "A discarded net is blocking her path!"),
            ("Ти позначаєш місце на карті для рятувальників.", "Ты отмечаешь место на карте для спасателей.", "You mark the location for the rescue team."),
            ("Вартовий спрямовує рятувального робота.", "Страж направляет спасательного робота.", "The Guardian guides a rescue robot."),
            ("Черепаха вільна! Риф знову безпечний.", "Черепаха свободна! Риф снова безопасен.", "The turtle is free! The reef is safe again."),
            ("Місію виконано! Твоя суперсила — турбота.", "Миссия выполнена! Твоя суперсила — забота.", "Mission complete! Your superpower is caring."),
        ),
    ),
    "kids_time": (
        ("Зниклий пісковий годинник", "Пропавшие песочные часы", "The missing hourglass"),
        (
            ("У музеї часу порожня одна вітрина.", "В музее времени одна витрина пуста.", "One case in the time museum is empty."),
            ("Хранителька показує тобі стару карту залів.", "Хранительница показывает тебе старую карту залов.", "The Keeper shows you an old museum map."),
            ("На трьох годинниках стрілки утворюють підказку.", "На трёх часах стрелки образуют подсказку.", "Three clock faces reveal a clue."),
            ("Ти знаходиш ті самі знаки на дверях архіву.", "Ты находишь те же знаки на дверях архива.", "You find the same symbols on the archive door."),
            ("Пісковий годинник не вкрали: його перенесли!", "Песочные часы не украли: их перенесли!", "The hourglass wasn't stolen; it was moved!"),
            ("Ти знаходиш його запис у старому каталозі.", "Ты находишь его запись в старом каталоге.", "You find its entry in an old catalogue."),
            ("Хранителька повертає експонат до його вітрини.", "Хранительница возвращает экспонат в его витрину.", "The Keeper returns the exhibit to its display."),
            ("Годинники б'ють разом. Таємницю розкрито!", "Часы бьют вместе. Тайна раскрыта!", "The clocks chime together. Mystery solved!"),
            ("Місію виконано! Твоя суперсила — спостережливість.", "Миссия выполнена! Твоя суперсила — наблюдательность.", "Mission complete! Your superpower is observation."),
        ),
    ),
}


def comic_art(theme):
    if theme not in COMIC_THEMES:
        raise ValueError("Unknown comic world")
    return ASSET_DIR / f"{theme}_comic.jpg"


def comic_frames(theme):
    """Return each of the nine illustrated panels in reading order."""
    with Image.open(comic_art(theme)) as source:
        source=source.convert("RGB")
        w,h=source.size
        frames=[]
        for i in range(9):
            col,row=i%3,i//3
            x0,y0=round(col*w/3),round(row*h/3)
            x1,y1=round((col+1)*w/3),round((row+1)*h/3)
            inset=max(3,min(w,h)//160)
            frames.append(source.crop((x0+inset,y0+inset,x1-inset,y1-inset)))
    return frames


def comic_captions(theme,language,name=None):
    title,story=COMIC_THEMES[theme]
    lines=[kids_text(language,line) for line in story]
    if name:
        for index in (0,4,8):
            lines[index]=f"{name}, {lines[index][:1].lower()}{lines[index][1:]}"
    return kids_text(language,title),lines


def comic_page(menu,size,theme,page_index=0,page_count=1):
    from app.render.kids_menu import WORLD_STAGE, _center, _font

    if page_count not in {1,3} or not 0<=page_index<page_count:
        raise ValueError("Invalid comic pagination")
    w,h=size
    dark,_,accent,metal=WORLD_STAGE[theme]
    canvas=Image.new("RGB",size,dark)
    draw=ImageDraw.Draw(canvas)
    m=round(w*.042)
    gap=round(min(size)*.013)
    name=getattr(menu,"kids_display_name",None)
    lang=menu.customer.language
    title,lines=comic_captions(theme,lang,name)
    _center(draw,title.upper(),(m,round(h*.014),w-m,round(h*.077)),
            round(min(w*.048,h*.053)),metal,bold=True,lines=1,complete=True)
    subtitle=kids_text(lang,("9 КАДРІВ / ТВОЯ ІСТОРІЯ","9 КАДРОВ / ТВОЯ ИСТОРИЯ","9 PANELS / YOUR STORY"))
    if name:
        subtitle=f"{name.upper()}  ·  {subtitle}"
    if page_count>1:
        subtitle+=f"  ·  {page_index+1}/{page_count}"
    _center(draw,subtitle,(m,round(h*.079),w-m,round(h*.119)),
            round(min(w*.028,h*.026)),"#F6E9D6",bold=True,lines=1,complete=True)
    frames=comic_frames(theme)
    cols=3 if page_count==1 else 1
    top=round(h*.133)
    bottom=round(h*.938)
    cell_w=(w-2*m-(cols-1)*gap)//cols
    cell_h=(bottom-top-2*gap)//3
    for offset in range(9 if page_count==1 else 3):
        index=offset+page_index*3 if page_count>1 else offset
        x=m+(offset%cols)*(cell_w+gap)
        y=top+(offset//cols)*(cell_h+gap)
        draw.rectangle((x,y,x+cell_w,y+cell_h),fill="#101820",outline=metal,width=max(2,gap//6))
        if page_count==1:
            # The image fills the entire comic panel with almost no crop;
            # compact, low caption ribbons are integrated into the artwork.
            fitted=ImageOps.fit(frames[index],(cell_w-2,cell_h-2),Image.Resampling.LANCZOS,centering=(.5,.38))
            canvas.paste(fitted,(x+1,y+1))
            cap=(x+gap//3,y+round(cell_h*.78),x+cell_w-gap//3,y+cell_h-gap//4)
        else:
            # Three full-size frames per mobile page leave room for a clear
            # caption; no need for a child to pinch-zoom each picture.
            art_h=round(cell_h*.76)
            cap=(x+gap,y+art_h,x+cell_w-gap,y+cell_h-gap//3)
            fitted=ImageOps.contain(frames[index],(cell_w-2,art_h-2),Image.Resampling.LANCZOS)
            canvas.paste(fitted,(x+(cell_w-fitted.width)//2,y+(art_h-fitted.height)//2))
        ribbon=Image.new("RGBA",(cap[2]-cap[0],cap[3]-cap[1]),(246,237,216,235))
        canvas.paste(ribbon,(cap[0],cap[1]),ribbon)
        _center(draw,lines[index],(cap[0]+gap//3,cap[1]+2,cap[2]-gap//3,cap[3]-2),
                round(min((cap[2]-cap[0])*.058,(cap[3]-cap[1])*.37)),
                "#202b35",bold=False,lines=3,complete=True)
        tag=max(24,round(min(cell_w,cell_h)*.12))
        draw.rectangle((x,y,x+tag,y+tag),fill=metal)
        draw.text((x+tag//2,y+tag//2),str(index+1),font=_font(round(tag*.58),True),anchor="mm",fill=dark)
    _center(draw,"LITTLE ADVENTURES  ·  OLGA VOLOSHENKO",(m,round(h*.95),w-m,round(h*.987)),
            round(min(w*.023,h*.022)),metal,bold=True,lines=1,complete=True)
    return canvas
