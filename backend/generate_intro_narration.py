"""
Generate static TTS narration audio for the course intro video.

Output directory:
  frontend/public/audio/intro/

File naming follows the frontend lookup rule in CourseIntroVideo.jsx:
  EN: slide_{id}.mp3
  Others: slide_{id}_{ui_lang}.mp3

Examples:
  cd backend
  python generate_intro_narration.py
  python generate_intro_narration.py --lang fr
  python generate_intro_narration.py --lang all
  python generate_intro_narration.py --lang jp --overwrite
"""

import argparse
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent / ".env")

from content_builder.zh.integrated_chinese.tasks.narration_audio import Task4DExplanationNarrator


SUPPORTED_UI_LANGS = [
    "zh",
    "en",
    "jp",
    "fr",
    "de",
    "ko",
    "es",
    "vi",
    "pt",
    "ar",
    "th",
    "ru",
    "id",
    "ms",
    "it",
    "hi",
]

# Frontend uses "jp"; TTS providers and env vars use "ja".
TTS_LANG_BY_UI_LANG = {
    "jp": "ja",
}

DEFAULT_AZURE_VOICE_BY_TTS_LANG = {
    "en": "en-US-GuyNeural",
    "zh": "zh-CN-YunxiNeural",
}

SLIDE_IDS = ["welcome", "sounds", "skills", "ai", "fsrs", "start"]

NARRATIONS = {
    "zh": {
        "welcome": "欢迎来到 Chilan，一个由 AI 驱动的中文学习平台。本课程培养真实的交流能力：听、说和打字。我们从第一原理出发，先从语音系统开始。",
        "sounds": "每个汉语音节都有声调，声调一变，意思也会完全改变。四个声调分别是高平调、上升调、降升调和下降调。掌握声调，是学习中文最重要的基础。",
        "skills": "本课程训练三项核心技能：听力、口语，以及使用拼音输入法打字。我们关注中文在日常数字生活中的真实使用方式，而不是手写。很快，你就能阅读、听懂、开口说，并且打出中文。",
        "ai": "答案先经过即时模式匹配。未匹配的答案由大型语言模型判断含义并给出解释，表达不同但含义相同的答案也可以被接受。",
        "fsrs": "你的复习计划由 FSRS 驱动，也就是自由间隔重复调度器。你掌握得好的内容会更少出现。比较困难的内容会更快回来。这能确保你的学习时间用在最需要的地方。",
        "start": "你已经准备好开始了。先从基础模块开始：拼音帮助你掌握语音系统，汉字帮助你理解结构。课程里的每一课，都会建立在这些基础之上。",
    },
    "en": {
        "welcome": "Welcome to Chilan, an AI-powered Chinese language learning platform. This course builds real communication skills: listening, speaking, and typing. We start from first principles, beginning with the sound system.",
        "sounds": "Every Chinese syllable has a tone, and changing the tone completely changes the meaning. The four tones are high and level, rising, falling-rising, and falling. Mastering tones is the single most important foundation in Chinese.",
        "skills": "This course trains three core skills: listening, speaking, and typing with a pinyin input method. We focus on how Chinese is actually used in daily digital life, not handwriting. You'll be able to read, listen, speak, and type before long.",
        "ai": "Answers are checked with instant pattern matching first. Other answers go to a large language model, which checks their meaning and explains its judgment. Equivalent wording can also be accepted.",
        "fsrs": "Your review schedule is powered by FSRS, the Free Spaced Repetition Scheduler. Items you know well come back less often. Tricky items reappear sooner. This ensures you spend your study time exactly where it's needed.",
        "start": "You're ready to begin. Start with the foundation modules: pinyin for the sound system, then Chinese characters for structure. Every lesson in the course builds on these foundations.",
    },
    "jp": {
        "welcome": "Chilanへようこそ。AIを活用した中国語学習プラットフォームです。このコースでは、聞く、話す、入力するという実用的なコミュニケーション能力を育てます。まずは原理から、音の体系から始めます。",
        "sounds": "中国語のすべての音節には声調があり、声調が変わると意味も大きく変わります。四つの声調は、高く平らな音、上がる音、下がって上がる音、そして下がる音です。声調を身につけることは、中国語学習でもっとも重要な基礎です。",
        "skills": "このコースでは、聞く力、話す力、そしてピンイン入力で文字を打つ力という三つの中心スキルを鍛えます。手書きではなく、日常のデジタル生活で中国語が実際に使われる方法に集中します。まもなく、読んで、聞いて、話して、入力できるようになります。",
        "ai": "まず回答をパターン照合します。一致しない回答は大規模言語モデルが意味を評価して解説します。表現が異なっても同じ意味なら正解として認められます。",
        "fsrs": "復習スケジュールはFSRS、つまり自由間隔反復スケジューラーによって管理されます。よく覚えている項目は少ない頻度で戻ってきます。難しい項目はより早く再登場します。これにより、学習時間を本当に必要なところに使えます。",
        "start": "準備はできました。まずは基礎モジュールから始めましょう。ピンインで音の体系を学び、次に漢字で構造を理解します。コース内のすべてのレッスンは、この基礎の上に積み重なります。",
    },
    "fr": {
        "welcome": "Bienvenue sur Chilan, une plateforme d'apprentissage du chinois propulsée par l'IA. Ce cours développe de vraies compétences de communication : écouter, parler et taper. Nous partons des principes de base, en commençant par le système phonétique.",
        "sounds": "Chaque syllabe chinoise a un ton, et changer le ton change complètement le sens. Les quatre tons sont haut et plat, montant, descendant puis montant, et descendant. Maîtriser les tons est la base la plus importante du chinois.",
        "skills": "Ce cours entraîne trois compétences essentielles : écouter, parler et taper avec une méthode de saisie pinyin. Nous nous concentrons sur l'utilisation réelle du chinois dans la vie numérique quotidienne, pas sur l'écriture manuscrite. Vous pourrez bientôt lire, écouter, parler et taper.",
        "ai": "Les réponses sont d’abord vérifiées par correspondance immédiate. Les autres sont évaluées par un grand modèle de langage qui vérifie le sens et explique son jugement. Des formulations équivalentes peuvent être acceptées.",
        "fsrs": "Votre calendrier de révision est alimenté par FSRS, le Free Spaced Repetition Scheduler. Les éléments que vous connaissez bien reviennent moins souvent. Les éléments difficiles réapparaissent plus vite. Cela garantit que votre temps d'étude va exactement là où il est nécessaire.",
        "start": "Vous êtes prêt à commencer. Démarrez avec les modules de base : le pinyin pour le système sonore, puis les caractères chinois pour la structure. Chaque leçon du cours s'appuie sur ces fondations.",
    },
    "de": {
        "welcome": "Willkommen bei Chilan, einer KI-gestützten Plattform zum Chinesischlernen. Dieser Kurs baut echte Kommunikationsfähigkeiten auf: Hören, Sprechen und Tippen. Wir beginnen bei den Grundlagen, zuerst mit dem Lautsystem.",
        "sounds": "Jede chinesische Silbe hat einen Ton, und ein anderer Ton kann die Bedeutung völlig verändern. Die vier Töne sind hoch und eben, steigend, fallend-steigend und fallend. Die Töne zu beherrschen ist die wichtigste Grundlage im Chinesischen.",
        "skills": "Dieser Kurs trainiert drei Kernfähigkeiten: Hören, Sprechen und Tippen mit einer Pinyin-Eingabemethode. Wir konzentrieren uns darauf, wie Chinesisch im digitalen Alltag wirklich verwendet wird, nicht auf Handschrift. Schon bald kannst du lesen, hören, sprechen und tippen.",
        "ai": "Zuerst werden Antworten direkt abgeglichen. Andere Antworten prüft ein großes Sprachmodell auf ihre Bedeutung und erklärt sein Urteil. Gleichbedeutende Formulierungen können ebenfalls akzeptiert werden.",
        "fsrs": "Dein Wiederholungsplan wird von FSRS gesteuert, dem Free Spaced Repetition Scheduler. Inhalte, die du gut kannst, kommen seltener zurück. Schwierige Inhalte erscheinen früher wieder. So nutzt du deine Lernzeit genau dort, wo sie am meisten gebraucht wird.",
        "start": "Du bist bereit zu beginnen. Starte mit den Grundlagenmodulen: Pinyin für das Lautsystem und danach chinesische Schriftzeichen für die Struktur. Jede Lektion in diesem Kurs baut auf diesen Grundlagen auf.",
    },
    "ko": {
        "welcome": "Chilan에 오신 것을 환영합니다. Chilan은 AI 기반 중국어 학습 플랫폼입니다. 이 과정은 듣기, 말하기, 타이핑이라는 실제 의사소통 능력을 길러 줍니다. 우리는 가장 기본 원리부터, 먼저 소리 체계부터 시작합니다.",
        "sounds": "중국어의 모든 음절에는 성조가 있고, 성조가 바뀌면 의미도 완전히 달라질 수 있습니다. 네 가지 성조는 높고 평평한 소리, 올라가는 소리, 내려갔다 올라가는 소리, 내려가는 소리입니다. 성조를 익히는 것은 중국어 학습의 가장 중요한 기초입니다.",
        "skills": "이 과정은 세 가지 핵심 능력을 훈련합니다. 듣기, 말하기, 그리고 병음 입력기로 타이핑하기입니다. 손글씨가 아니라, 디지털 일상에서 중국어가 실제로 쓰이는 방식에 집중합니다. 곧 읽고, 듣고, 말하고, 입력할 수 있게 됩니다.",
        "ai": "먼저 답변을 즉시 대조합니다. 일치하지 않는 답변은 대형 언어 모델이 의미를 평가하고 설명합니다. 표현이 달라도 의미가 같으면 정답으로 인정될 수 있습니다.",
        "fsrs": "복습 일정은 FSRS, 즉 자유 간격 반복 스케줄러가 관리합니다. 잘 아는 항목은 덜 자주 돌아오고, 어려운 항목은 더 빨리 다시 나타납니다. 그래서 학습 시간을 가장 필요한 곳에 쓸 수 있습니다.",
        "start": "이제 시작할 준비가 되었습니다. 먼저 기초 모듈부터 시작하세요. 병음은 소리 체계를 배우기 위한 것이고, 한자는 구조를 이해하기 위한 것입니다. 이 과정의 모든 수업은 이 기초 위에 쌓입니다.",
    },
    "es": {
        "welcome": "Bienvenido a Chilan, una plataforma para aprender chino impulsada por IA. Este curso desarrolla habilidades reales de comunicación: escuchar, hablar y escribir con el teclado. Empezamos desde los principios básicos, comenzando por el sistema de sonidos.",
        "sounds": "Cada sílaba china tiene un tono, y cambiar el tono puede cambiar completamente el significado. Los cuatro tonos son alto y plano, ascendente, descendente-ascendente y descendente. Dominar los tonos es la base más importante del chino.",
        "skills": "Este curso entrena tres habilidades centrales: escuchar, hablar y escribir con un método de entrada pinyin. Nos centramos en cómo se usa realmente el chino en la vida digital diaria, no en la escritura a mano. Pronto podrás leer, escuchar, hablar y escribir.",
        "ai": "Primero se comprueban las respuestas por coincidencia inmediata. Las demás pasan a un modelo de lenguaje que evalúa su significado y explica su juicio. También se pueden aceptar formulaciones equivalentes.",
        "fsrs": "Tu calendario de repaso funciona con FSRS, el programador gratuito de repetición espaciada. Los elementos que conoces bien vuelven con menos frecuencia. Los difíciles reaparecen antes. Así dedicas tu tiempo de estudio exactamente donde hace falta.",
        "start": "Ya estás listo para empezar. Comienza con los módulos de base: pinyin para el sistema de sonidos y luego caracteres chinos para la estructura. Cada lección del curso se construye sobre estos fundamentos.",
    },
    "vi": {
        "welcome": "Chào mừng bạn đến với Chilan, nền tảng học tiếng Trung được hỗ trợ bởi AI. Khóa học này xây dựng năng lực giao tiếp thật: nghe, nói và gõ. Chúng ta bắt đầu từ những nguyên lý cơ bản nhất, trước hết là hệ thống âm thanh.",
        "sounds": "Mỗi âm tiết tiếng Trung đều có thanh điệu, và khi đổi thanh điệu, nghĩa có thể thay đổi hoàn toàn. Bốn thanh là thanh cao ngang, thanh đi lên, thanh xuống rồi lên, và thanh đi xuống. Nắm vững thanh điệu là nền tảng quan trọng nhất khi học tiếng Trung.",
        "skills": "Khóa học này rèn ba kỹ năng chính: nghe, nói và gõ bằng bộ gõ pinyin. Chúng ta tập trung vào cách tiếng Trung thật sự được dùng trong đời sống số hằng ngày, không phải chữ viết tay. Không lâu nữa, bạn sẽ có thể đọc, nghe, nói và gõ tiếng Trung.",
        "ai": "Câu trả lời được so khớp trước. Những câu không khớp được mô hình ngôn ngữ lớn đánh giá ý nghĩa và giải thích. Cách diễn đạt khác nhưng cùng ý nghĩa vẫn có thể được chấp nhận.",
        "fsrs": "Lịch ôn tập của bạn được điều khiển bởi FSRS, bộ lập lịch lặp lại ngắt quãng miễn phí. Những nội dung bạn đã nắm chắc sẽ xuất hiện ít hơn. Những phần khó sẽ quay lại sớm hơn. Nhờ vậy, thời gian học của bạn được dùng đúng vào nơi cần nhất.",
        "start": "Bạn đã sẵn sàng bắt đầu. Hãy bắt đầu với các mô-đun nền tảng: pinyin cho hệ thống âm thanh, rồi chữ Hán cho cấu trúc. Mỗi bài học trong khóa đều được xây dựng trên những nền tảng này.",
    },
    "pt": {
        "welcome": "Bem-vindo ao Chilan, uma plataforma de aprendizado de chinês com IA. Este curso desenvolve habilidades reais de comunicação: ouvir, falar e digitar. Começamos pelos princípios fundamentais, primeiro pelo sistema de sons.",
        "sounds": "Cada sílaba chinesa tem um tom, e mudar o tom pode mudar completamente o significado. Os quatro tons são alto e nivelado, ascendente, descendente-ascendente e descendente. Dominar os tons é a base mais importante do chinês.",
        "skills": "Este curso treina três habilidades centrais: ouvir, falar e digitar com um método de entrada pinyin. Focamos em como o chinês é realmente usado na vida digital diária, não na escrita à mão. Em pouco tempo, você poderá ler, ouvir, falar e digitar.",
        "ai": "As respostas são verificadas primeiro por correspondência imediata. As demais passam por um modelo de linguagem que avalia o significado e explica sua decisão. Formulações equivalentes também podem ser aceitas.",
        "fsrs": "Seu calendário de revisão é alimentado pelo FSRS, o Free Spaced Repetition Scheduler. Itens que você conhece bem voltam com menos frequência. Itens difíceis reaparecem mais cedo. Isso garante que seu tempo de estudo seja usado exatamente onde é necessário.",
        "start": "Você está pronto para começar. Comece pelos módulos de base: pinyin para o sistema de sons e depois caracteres chineses para a estrutura. Cada lição do curso se constrói sobre essas fundações.",
    },
    "ar": {
        "welcome": "مرحبًا بك في Chilan، منصة لتعلّم الصينية مدعومة بالذكاء الاصطناعي. يبني هذا المساق مهارات تواصل حقيقية: الاستماع، والتحدث، والكتابة بلوحة المفاتيح. نبدأ من المبادئ الأساسية، بدءًا من نظام الأصوات.",
        "sounds": "لكل مقطع صوتي في الصينية نغمة، وتغيير النغمة قد يغيّر المعنى بالكامل. النغمات الأربع هي: عالية ومستوية، صاعدة، هابطة ثم صاعدة، وهابطة. إتقان النغمات هو أهم أساس في تعلّم الصينية.",
        "skills": "يدرّب هذا المساق ثلاث مهارات أساسية: الاستماع، والتحدث، والكتابة باستخدام طريقة إدخال بينيين. نركّز على الطريقة التي تُستخدم بها الصينية فعليًا في الحياة الرقمية اليومية، لا على الكتابة اليدوية. قريبًا ستتمكن من القراءة والاستماع والتحدث والكتابة.",
        "ai": "تُفحص الإجابات أولًا بالمطابقة الفورية. ويقيّم نموذج لغوي كبير معنى الإجابات الأخرى ويشرح حكمه. ويمكن قبول صياغات مختلفة تحمل المعنى نفسه.",
        "fsrs": "يعتمد جدول المراجعة لديك على FSRS، وهو نظام مجاني لجدولة التكرار المتباعد. العناصر التي تعرفها جيدًا تعود بوتيرة أقل. والعناصر الصعبة تظهر مرة أخرى في وقت أقرب. هكذا تستخدم وقت الدراسة في المكان الذي يحتاج إليه فعلًا.",
        "start": "أنت جاهز للبدء. ابدأ بوحدات الأساس: البينيين لفهم نظام الأصوات، ثم الحروف الصينية لفهم البنية. كل درس في هذا المساق يُبنى على هذه الأسس.",
    },
    "th": {
        "welcome": "ยินดีต้อนรับสู่ Chilan แพลตฟอร์มเรียนภาษาจีนที่ขับเคลื่อนด้วย AI คอร์สนี้สร้างทักษะการสื่อสารจริง ได้แก่ การฟัง การพูด และการพิมพ์ เราเริ่มจากหลักพื้นฐาน โดยเริ่มที่ระบบเสียงก่อน",
        "sounds": "พยางค์ภาษาจีนทุกพยางค์มีวรรณยุกต์ และเมื่อเปลี่ยนวรรณยุกต์ ความหมายก็อาจเปลี่ยนไปทั้งหมด วรรณยุกต์ทั้งสี่คือ เสียงสูงเรียบ เสียงขึ้น เสียงตกแล้วขึ้น และเสียงตก การเข้าใจวรรณยุกต์คือพื้นฐานที่สำคัญที่สุดของภาษาจีน",
        "skills": "คอร์สนี้ฝึกทักษะหลักสามอย่าง คือ การฟัง การพูด และการพิมพ์ด้วยระบบป้อนพินอิน เราเน้นวิธีใช้ภาษาจีนจริงในชีวิตดิจิทัลประจำวัน ไม่ใช่การเขียนด้วยมือ อีกไม่นานคุณจะอ่าน ฟัง พูด และพิมพ์ภาษาจีนได้",
        "ai": "ตรวจคำตอบด้วยการจับคู่รูปแบบก่อน คำตอบที่ไม่ตรงจะให้โมเดลภาษาขนาดใหญ่ประเมินความหมายและอธิบายผล คำตอบที่ใช้คำต่างกันแต่มีความหมายเดียวกันก็อาจยอมรับได้",
        "fsrs": "ตารางทบทวนของคุณขับเคลื่อนด้วย FSRS หรือระบบจัดตารางทบทวนแบบเว้นระยะฟรี สิ่งที่คุณจำได้ดีจะกลับมาน้อยลง สิ่งที่ยากจะกลับมาเร็วขึ้น วิธีนี้ช่วยให้คุณใช้เวลาเรียนกับส่วนที่จำเป็นที่สุด",
        "start": "คุณพร้อมเริ่มแล้ว เริ่มจากโมดูลพื้นฐานก่อน พินอินสำหรับระบบเสียง จากนั้นตัวอักษรจีนสำหรับโครงสร้าง ทุกบทเรียนในคอร์สนี้จะต่อยอดจากพื้นฐานเหล่านี้",
    },
    "ru": {
        "welcome": "Добро пожаловать в Chilan, платформу для изучения китайского языка с поддержкой ИИ. Этот курс развивает реальные навыки общения: аудирование, говорение и набор текста. Мы начинаем с базовых принципов, прежде всего со звуковой системы.",
        "sounds": "У каждого китайского слога есть тон, и изменение тона может полностью изменить значение. Четыре тона: высокий ровный, восходящий, нисходяще-восходящий и нисходящий. Овладение тонами — самая важная основа китайского языка.",
        "skills": "Этот курс тренирует три ключевых навыка: слушать, говорить и печатать с помощью ввода пиньинь. Мы сосредоточены на том, как китайский реально используется в повседневной цифровой жизни, а не на письме от руки. Скоро вы сможете читать, слушать, говорить и печатать.",
        "ai": "Сначала ответы проверяются прямым сравнением. Остальные оценивает большая языковая модель: она проверяет смысл и объясняет решение. Равнозначные формулировки также могут быть приняты.",
        "fsrs": "Ваш график повторения работает на FSRS, Free Spaced Repetition Scheduler. То, что вы хорошо знаете, возвращается реже. Сложные элементы появляются раньше. Так вы тратите учебное время именно там, где оно нужнее всего.",
        "start": "Вы готовы начать. Начните с базовых модулей: пиньинь для звуковой системы, затем китайские иероглифы для структуры. Каждый урок курса строится на этих основах.",
    },
    "id": {
        "welcome": "Selamat datang di Chilan, platform belajar bahasa Mandarin yang didukung AI. Kursus ini membangun keterampilan komunikasi nyata: mendengar, berbicara, dan mengetik. Kita mulai dari prinsip dasar, dimulai dengan sistem bunyi.",
        "sounds": "Setiap suku kata Mandarin memiliki nada, dan perubahan nada dapat mengubah makna sepenuhnya. Empat nada itu adalah tinggi dan datar, naik, turun lalu naik, dan turun. Menguasai nada adalah fondasi terpenting dalam bahasa Mandarin.",
        "skills": "Kursus ini melatih tiga keterampilan inti: mendengar, berbicara, dan mengetik dengan metode input pinyin. Kita berfokus pada bagaimana bahasa Mandarin benar-benar digunakan dalam kehidupan digital sehari-hari, bukan tulisan tangan. Tidak lama lagi, kamu akan bisa membaca, mendengar, berbicara, dan mengetik.",
        "ai": "Jawaban dicocokkan terlebih dahulu. Jawaban lain dinilai oleh model bahasa besar yang memeriksa makna dan menjelaskan keputusannya. Ungkapan berbeda dengan makna sama juga dapat diterima.",
        "fsrs": "Jadwal ulasanmu didukung oleh FSRS, Free Spaced Repetition Scheduler. Item yang sudah kamu kuasai muncul lebih jarang. Item yang sulit muncul kembali lebih cepat. Ini memastikan waktu belajarmu digunakan tepat di tempat yang paling dibutuhkan.",
        "start": "Kamu siap memulai. Mulailah dengan modul dasar: pinyin untuk sistem bunyi, lalu karakter Mandarin untuk struktur. Setiap pelajaran dalam kursus ini dibangun di atas fondasi tersebut.",
    },
    "ms": {
        "welcome": "Selamat datang ke Chilan, platform pembelajaran bahasa Cina yang dikuasakan oleh AI. Kursus ini membina kemahiran komunikasi sebenar: mendengar, bertutur dan menaip. Kita bermula daripada prinsip asas, iaitu sistem bunyi.",
        "sounds": "Setiap suku kata bahasa Cina mempunyai nada, dan perubahan nada boleh mengubah makna sepenuhnya. Empat nada itu ialah tinggi dan rata, menaik, turun kemudian naik, dan menurun. Menguasai nada ialah asas paling penting dalam bahasa Cina.",
        "skills": "Kursus ini melatih tiga kemahiran utama: mendengar, bertutur dan menaip menggunakan kaedah input pinyin. Kita menumpukan pada cara bahasa Cina benar-benar digunakan dalam kehidupan digital harian, bukan tulisan tangan. Tidak lama lagi, anda akan dapat membaca, mendengar, bertutur dan menaip.",
        "ai": "Jawapan dipadankan terlebih dahulu. Jawapan lain dinilai oleh model bahasa besar yang menyemak makna dan menjelaskan keputusannya. Ungkapan berbeza dengan makna sama juga boleh diterima.",
        "fsrs": "Jadual ulang kaji anda dikuasakan oleh FSRS, Free Spaced Repetition Scheduler. Item yang anda kuasai akan muncul dengan kurang kerap. Item yang sukar akan muncul semula lebih awal. Ini memastikan masa belajar anda digunakan tepat pada bahagian yang paling diperlukan.",
        "start": "Anda sudah bersedia untuk bermula. Mulakan dengan modul asas: pinyin untuk sistem bunyi, kemudian aksara Cina untuk struktur. Setiap pelajaran dalam kursus ini dibina di atas asas tersebut.",
    },
    "it": {
        "welcome": "Benvenuto su Chilan, una piattaforma per imparare il cinese potenziata dall'IA. Questo corso sviluppa vere abilità comunicative: ascoltare, parlare e digitare. Partiamo dai principi fondamentali, iniziando dal sistema dei suoni.",
        "sounds": "Ogni sillaba cinese ha un tono, e cambiare tono può cambiare completamente il significato. I quattro toni sono alto e piano, ascendente, discendente-ascendente e discendente. Padroneggiare i toni è la base più importante del cinese.",
        "skills": "Questo corso allena tre competenze centrali: ascoltare, parlare e digitare con un metodo di input pinyin. Ci concentriamo su come il cinese viene usato davvero nella vita digitale quotidiana, non sulla scrittura a mano. Presto sarai in grado di leggere, ascoltare, parlare e digitare.",
        "ai": "Le risposte vengono prima confrontate direttamente. Le altre passano a un modello linguistico che ne valuta il significato e spiega il giudizio. Anche formulazioni equivalenti possono essere accettate.",
        "fsrs": "Il tuo programma di ripasso è gestito da FSRS, il Free Spaced Repetition Scheduler. Gli elementi che conosci bene tornano meno spesso. Quelli difficili ricompaiono prima. Così usi il tuo tempo di studio esattamente dove serve.",
        "start": "Sei pronto per iniziare. Parti dai moduli fondamentali: pinyin per il sistema dei suoni, poi caratteri cinesi per la struttura. Ogni lezione del corso si costruisce su queste basi.",
    },
    "hi": {
        "welcome": "Chilan में आपका स्वागत है, जो एआई आधारित चीनी भाषा सीखने का प्लेटफॉर्म है। यह कोर्स वास्तविक संवाद कौशल विकसित करता है: सुनना, बोलना और टाइप करना। हम मूल सिद्धांतों से शुरू करते हैं, सबसे पहले ध्वनि प्रणाली से।",
        "sounds": "हर चीनी अक्षर का एक स्वर या टोन होता है, और टोन बदलने से अर्थ पूरी तरह बदल जाता है। चार टोन हैं: ऊँचा और समतल, ऊपर उठता हुआ, नीचे से ऊपर उठता हुआ, और नीचे गिरता हुआ। चीनी सीखने की सबसे महत्वपूर्ण नींव टोन को समझना है।",
        "skills": "यह कोर्स तीन मुख्य कौशल सिखाता है: सुनना, बोलना और पिनयिन इनपुट पद्धति से टाइप करना। हम हस्तलेखन के बजाय दैनिक डिजिटल जीवन में चीनी के वास्तविक उपयोग पर ध्यान देते हैं। जल्दी ही आप सुन, बोल, पढ़ और टाइप कर सकेंगे।",
        "ai": "उत्तरों की जांच पहले तुरंत पैटर्न मिलान से की जाती है। बाकी उत्तर एक बड़े भाषा मॉडल को भेजे जाते हैं, जो उनके अर्थ को समझकर स्पष्टीकरण देता है। समान अर्थ वाले अलग शब्दों को भी स्वीकार किया जाता है।",
        "fsrs": "आपकी रिवीज़न योजना FSRS, यानी फ्री स्पेस्ड रिपिटिशन शेड्यूलर द्वारा नियंत्रित होती है। जो विषय आप अच्छे से जानते हैं, वे कम आते हैं। कठिन विषय जल्दी वापस आते हैं। इससे आपका समय वहीं लगता है जहाँ सबसे अधिक आवश्यकता हो।",
        "start": "अब आप शुरू करने के लिए तैयार हैं। आधारभूत मॉड्यूल से शुरुआत करें: ध्वनि प्रणाली के लिए पिनयिन, फिर संरचना के लिए चीनी अक्षर। इस कोर्स का हर पाठ इसी नींव पर आधारित है।",
    },
}

BACKEND_DIR = Path(__file__).resolve().parent
OUTPUT_DIR = BACKEND_DIR.parent / "frontend" / "public" / "audio" / "intro"


def build_slides(ui_lang: str) -> list[dict[str, str]]:
    texts = NARRATIONS[ui_lang]
    return [{"id": slide_id, "narration": texts[slide_id]} for slide_id in SLIDE_IDS]


def output_suffix(ui_lang: str) -> str:
    return "" if ui_lang == "en" else f"_{ui_lang}"


def configure_intro_tts_defaults(tts_lang: str) -> None:
    """Prefer Azure for intro languages that otherwise fall back to global ali.
    Respects VoiceStudio when TTS_FORCE_PROVIDER or TTS_EXPLANATION_PROVIDER(_<LANG>) selects voicestudio/omnivoice."""
    lang_up = tts_lang.upper()
    provider_key = f"TTS_EXPLANATION_PROVIDER_{lang_up}"
    voice_key = f"TTS_EXPLANATION_VOICE_{lang_up}"
    explicit_provider = (
        os.environ.get("TTS_FORCE_PROVIDER")
        or os.environ.get(provider_key)
        or os.environ.get("TTS_EXPLANATION_PROVIDER")
        or ""
    ).strip().lower()
    if explicit_provider in {"voicestudio", "omnivoice"}:
        return
    default_voice = DEFAULT_AZURE_VOICE_BY_TTS_LANG.get(tts_lang)
    if default_voice and not os.environ.get(provider_key):
        os.environ[provider_key] = "azure"
    if default_voice and not os.environ.get(voice_key):
        os.environ[voice_key] = default_voice


def generate_language(
    ui_lang: str,
    *,
    overwrite: bool,
    delay: float,
    max_retries: int,
    progress_start: int,
    progress_total: int,
) -> tuple[int, int]:
    tts_lang = TTS_LANG_BY_UI_LANG.get(ui_lang, ui_lang)
    slides = build_slides(ui_lang)

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    configure_intro_tts_defaults(tts_lang)
    tts = Task4DExplanationNarrator()
    tts._configure_for_lang(tts_lang)
    tts._lang = tts_lang
    print(f"Language:     {ui_lang} (tts: {tts_lang})")
    print(f"TTS provider: {tts.provider}  voice: {tts.voice}")
    print(f"Single voice: {os.environ.get('TTS_EXPLANATION_SINGLE_VOICE', '0')}")
    print(f"Retries:      {max_retries}")
    print(f"Output dir:   {OUTPUT_DIR}\n")

    suffix = output_suffix(ui_lang)
    ok, fail = 0, 0
    language_started = time.monotonic()
    for local_index, slide in enumerate(slides, start=1):
        slide_id = slide["id"]
        text = slide["narration"]
        narration_id = "ai_regex_llm" if slide_id == "ai" else slide_id
        out_path = OUTPUT_DIR / f"slide_{narration_id}{suffix}.mp3"
        progress_index = progress_start + local_index
        progress_label = f"{progress_index}/{progress_total}" if progress_total else f"{local_index}/{len(slides)}"

        if out_path.exists() and out_path.stat().st_size > 100 and not overwrite:
            size_kb = out_path.stat().st_size // 1024
            print(f"  [{progress_label}] {ui_lang}:{slide_id} SKIP -> {out_path.name} ({size_kb} KB)", flush=True)
            ok += 1
            continue

        print(
            f"  [{progress_label}] {ui_lang}:{slide_id} START -> {out_path.name} "
            f"| voice={tts.voice} | chars={len(text)}",
            flush=True,
        )
        started = time.monotonic()
        try:
            tts._synthesize(text, out_path, max_retries=max_retries)
            from content_builder.core.audio_encoding import ensure_delivery_mp3
            ensure_delivery_mp3(out_path)
            size_kb = out_path.stat().st_size // 1024
            elapsed = time.monotonic() - started
            print(f"      OK   {elapsed:5.1f}s -> {out_path.name} ({size_kb} KB)", flush=True)
            ok += 1
            if delay > 0:
                time.sleep(delay)
        except Exception as exc:
            elapsed = time.monotonic() - started
            print(f"      FAIL {elapsed:5.1f}s -> {exc}", flush=True)
            fail += 1

    language_elapsed = time.monotonic() - language_started
    print(f"Language {ui_lang} done: {ok} ok, {fail} failed in {language_elapsed:.1f}s.\n", flush=True)
    return ok, fail


def main():
    choices = ["all", *SUPPORTED_UI_LANGS]
    parser = argparse.ArgumentParser(description="Generate intro narration audio")
    parser.add_argument(
        "--lang",
        default="en",
        choices=choices,
        help="UI language code, or 'all' (default: en)",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Regenerate files even when valid output files already exist.",
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=2.0,
        help="Seconds to wait after each successful TTS call (default: 2.0).",
    )
    parser.add_argument(
        "--max-retries",
        type=int,
        default=3,
        help="Maximum TTS retry attempts per slide (default: 3).",
    )
    parser.add_argument(
        "--code-switch",
        action="store_true",
        help="Allow CJK chunks to switch to the configured Chinese voice. Intro narration defaults to single-voice output.",
    )
    args = parser.parse_args()

    if not args.code_switch:
        os.environ["TTS_EXPLANATION_SINGLE_VOICE"] = "1"

    langs = SUPPORTED_UI_LANGS if args.lang == "all" else [args.lang]
    progress_total = len(langs) * len(SLIDE_IDS)
    progress_offset = 0
    total_ok, total_fail = 0, 0
    for ui_lang in langs:
        ok, fail = generate_language(
            ui_lang,
            overwrite=args.overwrite,
            delay=args.delay,
            max_retries=args.max_retries,
            progress_start=progress_offset,
            progress_total=progress_total,
        )
        progress_offset += len(SLIDE_IDS)
        total_ok += ok
        total_fail += fail

    print(f"All done: {total_ok} ok, {total_fail} failed.")
    print("Frontend URL pattern: /media/intro/slide_{id}.mp3 or /media/intro/slide_{id}_{ui_lang}.mp3")
    if total_fail:
        sys.exit(1)


if __name__ == "__main__":
    main()

