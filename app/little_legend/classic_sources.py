"""Sources for independent retellings of documented traditional plots.

The current edition uses our own outlines, not a copy of the linked text,
translation, illustrations or a film adaptation.
"""
from dataclasses import dataclass

Text = tuple[str, str, str]  # Ukrainian, Russian, English


@dataclass(frozen=True)
class ClassicTale:
    titles: Text
    heroes: Text
    scenes: tuple[Text, Text, Text]
    source: str
    version: str
    aliases: tuple[str, ...] = ()


AFANASYEV = (
    "https://ru.wikisource.org/wiki/"
    "%D0%9D%D0%B0%D1%80%D0%BE%D0%B4%D0%BD%D1%8B%D0%B5_"
    "%D1%80%D1%83%D1%81%D1%81%D0%BA%D0%B8%D0%B5_"
    "%D1%81%D0%BA%D0%B0%D0%B7%D0%BA%D0%B8_(%D0%90%D1%84%D0%B0%D0%BD%D0%B0%D1%81%D1%8C%D0%B5%D0%B2)"
)
PERRAULT = "https://www.gutenberg.org/ebooks/29021"
ANDERSEN = "https://www.gutenberg.org/ebooks/32571"
GRIMM = "https://www.gutenberg.org/ebooks/2591"
TALES = {
    "kolobok": ClassicTale(
        ("Колобок", "Колобок", "Kolobok"), ("Колобок", "Колобок", "Kolobok"),
        (
            ("Герой викочується з дому, щоб пізнати світ.",
             "Герой укатывается из дома, чтобы увидеть мир.", "The hero rolls away from home to see the world."),
            ("Звірі зупиняють героя, але пісня допомагає йому рушити далі.",
             "Звери останавливают героя, но песенка помогает ему продолжить путь.",
             "Animals stop the hero along the path, but a song helps each time."),
            ("Хитра лисиця просить підкотитися ближче, і герой має помітити пастку.",
             "Хитрая лиса просит подкатиться поближе, и герою предстоит заметить ловушку.",
             "A clever fox asks the hero to roll closer, and the hero must spot the trap."),
        ), AFANASYEV, "Afanasyev, traditional tale No. 36",
    ),
    "geese": ClassicTale(
        ("Гуси-лебеді", "Гуси-лебеди", "The Magic Swan Geese"),
        ("Сестра", "Сестра", "Sister"),
        (
            ("Гуси забирають братика, і герой вирушає його шукати.",
             "Гуси уносят брата, и герой отправляется его искать.", "Geese take the little brother; the hero follows."),
            ("Герой знаходить братика й на зворотному шляху просить допомоги.",
             "Герой находит брата и на обратном пути просит помощи.",
             "The hero finds the brother and asks for help on the way back."),
            ("Піч, яблуня й річка ховають дітей від гусей, і діти повертаються додому.",
             "Печь, яблоня и река укрывают детей от гусей, и дети возвращаются домой.",
             "An oven, an apple tree and a river hide the children until they can get home."),
        ), AFANASYEV, "Afanasyev, traditional tale No. 113",
    ),
    "frost": ClassicTale(
        ("Морозко", "Морозко", "Father Frost"), ("Пасербиця", "Падчерица", "Stepdaughter"),
        (
            ("Герой залишається на самоті у зимовому лісі.",
             "Герой остаётся один в зимнем лесу.", "The hero is left alone in a winter forest."),
            ("Морозко запитує, чи не змерз герой, і чує добру відповідь.",
             "Морозко спрашивает, не замёрз ли герой, и слышит добрый ответ.",
             "Father Frost asks how the hero is doing and hears a gracious answer."),
            ("Морозко допомагає герою повернутися додому із зимовими дарами.",
             "Морозко помогает герою вернуться домой с зимними дарами.",
             "Father Frost helps the hero return home with winter gifts."),
        ), AFANASYEV, "Afanasyev, traditional tale Nos. 95–96",
        ("Морозко Афанасьева",),
    ),
    "frog-princess": ClassicTale(
        ("Царівна-жаба", "Царевна-лягушка", "The Frog Princess"),
        ("Іван-царевич", "Иван-царевич", "Prince Ivan"),
        (
            ("Стріла приводить героя до зачарованої жаби.",
             "Стрела приводит героя к зачарованной лягушке.", "An arrow leads the hero to an enchanted frog."),
            ("Герой поспішає позбутися жаб'ячої шкіри, і царівна зникає.",
             "Герой спешит избавиться от лягушачьей кожи, и царевна исчезает.",
             "The hero rushes to get rid of the frog skin, and the princess vanishes."),
            ("Герой вирушає за царівною і вчиться приймати допомогу.",
             "Герой идёт искать царевну и учится принимать помощь.",
             "The hero goes in search of the princess and learns to accept help."),
        ), AFANASYEV, "Afanasyev, traditional tale Nos. 267–269",
    ),
    "cinderella": ClassicTale(
        ("Попелюшка", "Золушка", "Cinderella"), ("Попелюшка", "Золушка", "Cinderella"),
        (
            ("Хрещена фея допомагає герою потрапити на бал до півночі.",
             "Крёстная фея помогает герою попасть на бал до полуночи.",
             "A fairy godmother helps the hero attend the ball until midnight."),
            ("Опівночі герой тікає і губить кришталевий черевичок.",
             "В полночь герой убегает и теряет хрустальную туфельку.",
             "At midnight the hero flees and loses a glass slipper."),
            ("За черевичком героя знаходять, і він сам вирішує, як змінити своє життя.",
             "По туфельке героя находят, и он сам решает, как изменить свою жизнь.",
             "The slipper leads back to the hero, who chooses how to change their life."),
        ), PERRAULT, "Charles Perrault, Cinderella or the Little Glass Slipper",
        ("Cinderella or the Little Glass Slipper", "Золушка или хрустальная туфелька"),
    ),
    "red-cap": ClassicTale(
        ("Червона Шапочка", "Красная Шапочка", "Little Red Riding Hood"),
        ("Червона Шапочка", "Красная Шапочка", "Little Red Cap"),
        (
            ("Герой несе частування бабусі й зустрічає вовка в лісі.",
             "Герой несёт угощение бабушке и встречает волка в лесу.",
             "The hero takes a treat to Grandma and meets a wolf in the woods."),
            ("Вовк приходить першим і намагається видати себе за бабусю.",
             "Волк приходит первым и пытается выдать себя за бабушку.",
             "The wolf arrives first and pretends to be Grandma."),
            ("Герой помічає підміну і кличе на допомогу, щоб урятувати бабусю.",
             "Герой замечает подмену и зовёт на помощь, чтобы спасти бабушку.",
             "The hero notices the disguise and calls for help to save Grandma."),
        ), GRIMM, "Brothers Grimm, Little Red-Cap; child-friendly resolution",
        ("Little Red-Cap", "Rotkäppchen"),
    ),
    "puss": ClassicTale(
        ("Кіт у чоботях", "Кот в сапогах", "Puss in Boots"),
        ("Кіт", "Кот", "Puss"),
        (
            ("Герой отримує чоботи й вирішує допомогти своєму другові.",
             "Герой получает сапоги и решает помочь другу.", "The hero gets some boots and decides to help a friend."),
            ("Герой вигадує план і зустрічає володаря, здатного змінювати подобу.",
             "Герой придумывает план и встречает хозяина замка, умеющего менять облик.",
             "The hero makes a plan and meets a shapeshifter who rules a castle."),
            ("Кмітливість допомагає герою змінити долю друга.",
             "Находчивость помогает герою изменить судьбу друга.",
             "Resourcefulness helps the hero change their friend's fortune."),
        ), PERRAULT, "Charles Perrault, The Master Cat; or Puss in Boots",
        ("Le Chat botté", "The Master Cat"),
    ),
    "snow-queen": ClassicTale(
        ("Снігова королева", "Снежная королева", "The Snow Queen"),
        ("Герда", "Герда", "Gerda"),
        (
            ("Друг героя зникає після зустрічі зі Сніговою королевою.",
             "Друг героя исчезает после встречи со Снежной королевой.",
             "The hero's friend disappears after meeting the Snow Queen."),
            ("Герой рушає на північ, знаходячи помічників у дорозі.",
             "Герой отправляется на север и находит помощников по дороге.",
             "The hero travels north and finds helpers along the way."),
            ("У крижаному палаці герой повертає другові пам'ять і веде його додому.",
             "В ледяном дворце герой возвращает другу память и ведёт его домой.",
             "In the ice palace the hero restores the friend's memory and leads them home."),
        ), ANDERSEN, "Hans Christian Andersen, The Snow Queen",
        ("Snow Queen", "Snedronningen"),
    ),
    "ugly-duckling": ClassicTale(
        ("Гидке каченя", "Гадкий утёнок", "The Ugly Duckling"),
        ("Каченя", "Утёнок", "Duckling"),
        (
            ("Герой не схожий на інших мешканців двору і вирушає в дорогу.",
             "Герой не похож на других обитателей двора и отправляется в путь.",
             "The hero looks different from the other farmyard birds and sets out alone."),
            ("Герой переживає холодну зиму і навесні зустрічає лебедів.",
             "Герой переживает холодную зиму и весной встречает лебедей.",
             "After a cold winter the hero meets swans in spring."),
            ("У воді герой бачить своє відображення й нарешті знаходить своїх.",
             "В воде герой видит своё отражение и наконец находит своих.",
             "In the water the hero sees their reflection and finally finds their flock."),
        ), ANDERSEN, "Hans Christian Andersen, The Ugly Duckling",
        ("Ugly Duckling",),
    ),
    "thumbelina": ClassicTale(
        ("Дюймовочка", "Дюймовочка", "Thumbelina"),
        ("Дюймовочка", "Дюймовочка", "Thumbelina"),
        (
            ("Крихітний герой вирушає у світ із квітки.",
             "Крошечный герой отправляется в мир из цветка.",
             "A tiny hero emerges from a flower and goes into the world."),
            ("Герой доглядає поранену ластівку, яку знайшов під землею.",
             "Герой выхаживает раненую ласточку, найденную под землёй.",
             "The hero cares for an injured swallow found underground."),
            ("Ластівка допомагає герою дістатися країни квітів.",
             "Ласточка помогает герою добраться до страны цветов.",
             "The swallow helps the hero reach the land of flowers."),
        ), ANDERSEN, "Hans Christian Andersen, Little Thumbelina",
        ("Little Thumbelina", "Tommelise"),
    ),
    "hansel-gretel": ClassicTale(
        ("Гензель і Гретель", "Гензель и Гретель", "Hansel and Gretel"),
        ("Гретель", "Гретель", "Gretel"),
        (
            ("Діти губляться в лісі й знаходять будиночок із солодощів.",
             "Дети теряются в лесу и находят домик из сладостей.",
             "Two children lose their way in the woods and find a house made of sweets."),
            ("Господиня будинку розставляє пастку, а герой шукає вихід.",
             "Хозяйка домика ставит ловушку, а герой ищет выход.",
             "The owner of the house sets a trap, and the hero looks for a way out."),
            ("Герой допомагає братові втекти, і разом вони повертаються додому.",
             "Герой помогает брату выбраться, и вместе они возвращаются домой.",
             "The hero helps the brother escape and the children go home together."),
        ), GRIMM, "Brothers Grimm, Hansel and Gretel",
        ("Hänsel und Gretel",),
    ),
    "momotaro": ClassicTale(
        ("Момотаро", "Момотаро", "Momotaro"), ("Момотаро", "Момотаро", "Momotaro"),
        (
            ("Хлопчик із персика вирушає допомогти своєму селищу.",
             "Мальчик из персика отправляется помочь своей деревне.",
             "A boy from a peach sets out to help his village."),
            ("Дорогою він ділиться їжею і знаходить трьох друзів.",
             "По дороге он делится едой и находит трёх друзей.",
             "He shares his food on the road and makes three friends."),
            ("Друзі дістаються острова й разом повертають загублене селищем.",
             "Друзья добираются до острова и вместе возвращают потерянное деревней.",
             "The friends reach an island and together recover what the village lost."),
        ), "https://www.gutenberg.org/ebooks/4018", "Yei Theodora Ozaki, Momotaro, or the Story of the Son of a Peach",
        ("Momotarō", "Момотаро мальчик из персика"),
    ),

    "turnip": ClassicTale(
        ("Ріпка", "Репка", "The Enormous Turnip"), ("Дідусь", "Дедушка", "Grandfather"),
        (
            ("Герой саджає ріпку, яка виростає величезною.",
             "Герой сажает репку, и та вырастает огромной.", "The hero plants a turnip that grows enormous."),
            ("Герой не може витягти її сам і збирає помічників.",
             "Герой не может вытащить её один и зовёт помощников.", "The hero cannot pull it out alone and calls for help."),
            ("Після допомоги маленької мишки вся команда витягає ріпку.",
             "С помощью маленькой мышки команда наконец вытягивает репку.",
             "With a little mouse helping, the team finally pulls the turnip out."),
        ), AFANASYEV, "Afanasyev, traditional tale No. 89",
        ("The Giant Turnip", "Giant Turnip"),
    ),
    "firebird-wolf": ClassicTale(
        ("Іван-царевич і сірий вовк", "Иван-царевич и серый волк", "Prince Ivan and the Grey Wolf"),
        ("Іван-царевич", "Иван-царевич", "Prince Ivan"),
        (
            ("Герой вирушає на пошуки жар-птиці й зустрічає сірого вовка.",
             "Герой отправляется на поиски жар-птицы и встречает серого волка.",
             "The hero sets out to find the Firebird and meets a grey wolf."),
            ("Вовк допомагає пройти випробування у чужих царствах.",
             "Волк помогает пройти испытания в чужих царствах.",
             "The wolf helps the hero face trials in distant kingdoms."),
            ("Вірність і кмітливість допомагають друзям повернутися додому.",
             "Верность и находчивость помогают друзьям вернуться домой.",
             "Loyalty and ingenuity help the friends return home."),
        ), AFANASYEV, "Afanasyev, Tale of Prince Ivan, the Firebird and the Grey Wolf",
        ("Сказка об Иване-царевиче, жар-птице и о сером волке", "Ivan Tsarevich and the Grey Wolf"),
    ),
    "three-pigs": ClassicTale(
        ("Троє поросят", "Три поросёнка", "The Three Little Pigs"), ("Порося", "Поросёнок", "Little pig"),
        (
            ("Троє друзів будують оселі з різних матеріалів.",
             "Трое друзей строят домики из разных материалов.", "Three friends build homes from different materials."),
            ("Вовк руйнує слабші оселі, і друзі збираються разом.",
             "Волк разрушает непрочные домики, и друзья собираются вместе.",
             "A wolf destroys the weaker houses, so the friends gather together."),
            ("Міцний будинок і спільний план допомагають їм зупинити вовка.",
             "Крепкий дом и общий план помогают им остановить волка.",
             "The strong house and a shared plan help them stop the wolf."),
        ), "https://www.gutenberg.org/ebooks/7439", "Joseph Jacobs, The Story of the Three Little Pigs",
        ("Three Little Pigs", "The Story of the Three Little Pigs"),
    ),
    "beanstalk": ClassicTale(
        ("Джек і бобове стебло", "Джек и бобовый стебель", "Jack and the Beanstalk"), ("Джек", "Джек", "Jack"),
        (
            ("Диво-боби виростають до хмар, і герой підіймається вгору.",
             "Чудо-бобы вырастают до облаков, и герой поднимается вверх.",
             "Magic beans grow above the clouds, and the hero climbs them."),
            ("У хмарах герой знаходить замок велетня й мусить діяти обережно.",
             "В облаках герой находит замок великана и действует осторожно.",
             "The hero finds a giant’s castle in the clouds and must act carefully."),
            ("Герой спускається додому та знаходить спосіб зупинити погоню.",
             "Герой спускается домой и находит способ остановить погоню.",
             "The hero gets home and finds a way to stop the chase."),
        ), "https://www.gutenberg.org/ebooks/7439", "Joseph Jacobs, Jack and the Beanstalk",
    ),
    "aladdin": ClassicTale(
        ("Аладдін і чарівна лампа", "Аладдин и волшебная лампа", "Aladdin and the Wonderful Lamp"),
        ("Аладдін", "Аладдин", "Aladdin"),
        (
            ("Чарівник відправляє героя до печери за старою лампою.",
             "Колдун отправляет героя в пещеру за старой лампой.",
             "A magician sends the hero to a cave to fetch an old lamp."),
            ("Герой випадково викликає джина, а чарівник намагається забрати лампу.",
             "Герой случайно вызывает джинна, а колдун пытается забрать лампу.",
             "The hero accidentally summons a genie, and the magician tries to reclaim the lamp."),
            ("Герой перехитрює чарівника й рятує своїх близьких.",
             "Герой перехитряет колдуна и спасает близких.",
             "The hero outwits the magician and saves the people they love."),
        ), "https://www.gutenberg.org/ebooks/503", "Andrew Lang, Aladdin and the Wonderful Lamp",
        ("Аладдин", "Аладдін", "Aladdin", "Aladdin and the Magic Lamp"),
    ),
    "rapunzel": ClassicTale(
        ("Рапунцель", "Рапунцель", "Rapunzel"), ("Рапунцель", "Рапунцель", "Rapunzel"),
        (
            ("Чаклунка тримає героя у вежі, до якої немає сходів.",
             "Колдунья держит героя в башне без лестницы.",
             "A sorceress keeps the hero in a tower without stairs."),
            ("Герой знаходить друга й разом із ним планує вихід із вежі.",
             "Герой находит друга и вместе с ним придумывает, как выбраться из башни.",
             "The hero makes a friend and together they plan a way out."),
            ("Після розлуки друзі знову зустрічаються й починають нове життя.",
             "После разлуки друзья снова встречаются и начинают новую жизнь.",
             "After being separated, the friends reunite and start a new life."),
        ), GRIMM, "Brothers Grimm, Rapunzel",
    ),

    "mitten": ClassicTale(
        ("Рукавичка", "Рукавичка", "The Mitten"), ("Мишка", "Мышка", "Mouse"),
        (
            ("Мишка знаходить у снігу загублену рукавичку й ховається від холоду.",
             "Мышка находит в снегу рукавичку и прячется от холода.",
             "A mouse finds a lost mitten in the snow and takes shelter."),
            ("До рукавички по черзі просяться інші звірі, і герой ділиться теплом.",
             "Другие звери по очереди просятся внутрь, и герой делится теплом.",
             "Other animals ask to come in, and the hero shares the warm shelter."),
            ("Коли господар повертається, звірі розбігаються зі своєї схованки.",
             "Когда хозяин возвращается, звери разбегаются из укрытия.",
             "When the owner returns, the animals scatter from their shelter."),
        ),
        "https://uk.wikisource.org/wiki/%D0%A0%D1%83%D0%BA%D0%B0%D0%B2%D0%B8%D1%87%D0%BA%D0%B0_%28%D0%BA%D0%B0%D0%B7%D0%BA%D0%B0%29",
        "Ukrainian folk tale, Rukavychka; recorded in historical collections",
    ),
    "vasilisa": ClassicTale(
        ("Василиса Прекрасна", "Василиса Прекрасная", "Vasilisa the Beautiful"),
        ("Василиса", "Василиса", "Vasilisa"),
        (
            ("Герой вирушає по вогонь до лісової хатинки.",
             "Герой отправляется за огнём к лесной избушке.",
             "The hero goes to a hut in the forest to fetch a light."),
            ("Добра лялька допомагає виконати непрості завдання.",
             "Добрая куколка помогает выполнить трудные задания.",
             "A kind doll helps the hero complete difficult tasks."),
            ("Герой виходить із лісу зі світлом і знаходить власний шлях.",
             "Герой выходит из леса со светом и находит свой путь.",
             "The hero leaves the forest with a light and finds a new path."),
        ), AFANASYEV, "Afanasyev, traditional tale No. 104",
    ),
    "sivka": ClassicTale(
        ("Сивко-Бурко", "Сивка-бурка", "Sivko-Burko"), ("Іван", "Иван", "Ivan"),
        (
            ("Герой виконує обіцянку й зустрічає чарівного коня.",
             "Герой выполняет обещание и встречает волшебного коня.",
             "The hero keeps a promise and meets a magic horse."),
            ("Вершник і кінь беруться за випробування біля високої вежі.",
             "Всадник и конь берутся за испытание у высокой башни.",
             "The rider and horse accept a challenge at a high tower."),
            ("Перстень допомагає впізнати вершника, хоча раніше його недооцінювали.",
             "Кольцо выдаёт имя всадника, которого раньше недооценивали.",
             "A ring reveals the identity of the rider people had underestimated."),
        ), AFANASYEV, "Afanasyev, traditional tale Nos. 179–181", ("Сивко-бурко",),
    ),
}
