"""Time the offline monitor form walkthrough against the approved voice."""

import subprocess
from pathlib import Path


def capture_form(page, work: Path, ticket, plan):
    shots = [s for chapter in plan["chapters"] for s in chapter["shots"]][8:13]
    lines = [line["start"] for shot in shots for line in shot["lines"]]
    start, end = shots[0]["start"], shots[-1]["end"]
    page.add_style_tag(content="""
        html{scroll-behavior:instant}
        body{padding-top:64px}
        #film{position:fixed;inset:0 0 auto;z-index:90;background:#071b2a;
          padding:18px 34px;border-bottom:1px solid #407589;color:#96eeff;
          font:600 19px/1.35 system-ui;display:flex;justify-content:space-between}
        #film b{color:#ffcb77;font:500 15px/1.7 Menlo,monospace}
        .focus-shot{outline:3px solid #ffca72!important;outline-offset:5px;border-radius:6px}
        #ticket::selection{background:#ffcb77;color:#031824}
        body::after{content:'';display:block;height:260px}
    """)
    page.evaluate("""() => {
      const header=document.createElement("div");header.id="film";
      header.innerHTML="<span></span><b>OFFLINE  /  FORMULARPROBE</b>";
      document.body.append(header);
    }""")
    frames = []

    def frame(t, title, selector, excerpt=None, scroll=0):
        page.evaluate("""([title,selector,excerpt,scroll])=>{
          document.querySelector('#film span').textContent='NATSForge    /    '+title;
          document.querySelectorAll('.focus-shot').forEach(e=>e.classList.remove('focus-shot'));
          const el=document.querySelector(selector);
          el.classList.add('focus-shot');
          document.activeElement.blur();
          if(excerpt){
            const field=document.querySelector('#ticket'),start=field.value.indexOf(excerpt);
            if(start<0) throw Error(excerpt);
            field.focus();field.setSelectionRange(start,start+excerpt.length);
            field.scrollTop=excerpt.startsWith('Schreibe')||excerpt.startsWith('Bestehende')?field.scrollHeight:0;
          }
          window.scrollTo(0,scroll);
        }""", [title, selector, excerpt, scroll])
        image = f"take-{len(frames):02}.png"
        page.wait_for_timeout(180)
        page.screenshot(path=work / image)
        frames.append((t,image))

    page.locator("#ticket-file").set_input_files(ticket)
    page.wait_for_function("document.querySelector('#ticket').value.includes('Kompakt')")
    page.screenshot()
    frame(start, "Ticket geladen · Kompakt", "#ticket", "Pomodoro um das Profil „Kompakt“ ergänzen")
    frame(lines[1], "Arbeitszeit", "#ticket", "20:00 Minuten Fokus")
    frame(lines[2], "Aktive Auswahl", "#ticket", "markiert „Kompakt“ als aktiv")
    frame(lines[3], "Profilwechsel", "#ticket", "Während der Timer läuft oder mitten in einer Phase pausiert ist, hat ein Profilwechsel keine Wirkung.")
    frame(lines[5], "Pausierte Sitzung", "#ticket", "mitten in einer Phase pausiert")
    frame(lines[6], "Bestehende Profile", "#ticket", "Die bisherigen Profile und ihre Zeiten bleiben unverändert.")
    frame(lines[7], "Neue Tests", "#ticket", "Schreibe neue automatisierte Tests")
    frame(lines[8], "Umfang der Änderung", "#ticket", "Bestehende Tests, Routen und Abhängigkeiten bleiben unverändert.")
    page.locator("#run-repo").select_option("pomodoro-film")
    frame(lines[9], "Zielprojekt", "#run-repo", scroll=148)
    frame(lines[10], "Hinweis zum Testbefehl", "#repo-hint", scroll=148)
    frame(lines[11], "Maßgeblich ist factory.toml", "#repo-hint", scroll=148)
    frame(lines[12], "Unabhängige Prüfung", "#run-review-mode", scroll=148)
    page.locator(".advanced summary").click()
    page.locator("#run-strategy").select_option("implement")
    frame(lines[13], "Umsetzung", "#run-strategy", scroll=196)
    page.locator("#run-research-mode").select_option("off")
    frame(lines[14], "Ohne zusätzliche Recherche", "#run-research-mode", scroll=196)
    frame(end-2, "Bereit zum Start", "#run-form button[type=submit]", scroll=196)
    records = []
    for (t, image), stop in zip(frames, [v[0] for v in frames[1:]]+[end], strict=True):
        records.extend([f"file '{image}'", f"duration {stop-t:.3f}"])
    (work / "shots.txt").write_text("\n".join([*records,records[-2]])+"\n")
    (work / "interval.txt").write_text(f"{start} {end-start:.3f}")


def encode(work, output):
    start, length = (work/"interval.txt").read_text().split()
    subprocess.run(["ffmpeg","-v","error","-y","-f","concat","-i","shots.txt",
                    "-ss",start,"-i",str(output/"NATSForge-Langfassung.m4a"),
                    "-vf","fps=25,scale=1920:1080:flags=lanczos","-t",length,
                    "-c:v","libx264","-crf","15","-preset","veryfast","-pix_fmt","yuv420p",
                    "-c:a","aac","-b:a","160k","-movflags","+faststart",
                    str(output/"Formularprobe.mp4")],check=True,cwd=work)
