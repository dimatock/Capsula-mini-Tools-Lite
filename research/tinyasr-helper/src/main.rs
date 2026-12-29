//! Recognizer for the speaker: loads the model, waits for a finished recording,
//! writes the words. Lives in its own process so that a crash or lack of memory
//! cannot take the assistant down.
//!
//! tinyasr MODEL VAD PCM OUT THREADS BEAM PARENT KEEP
//! PCM: s16le mono 16 kHz, appears by rename and is deleted once read.
//! OUT: "start end word" lines, also by rename. PARENT: pid; exits when it is gone.
//! KEEP: 1 - stay loaded and wait for the next recording, 0 - exit after one.
//! PCM of "-" reads paths from stdin and prints the text (bench only).

use std::io::Write;
use std::time::{Duration, Instant};
use tinyasr::{Models, Transcription, Word};

fn fail(text: &str) -> ! {
    eprintln!("{text}");
    std::process::exit(1)
}

fn decode(m: &Models, raw: &[u8], beam: usize) -> Vec<Word> {
    let pcm: Vec<f32> = raw.chunks_exact(2).map(|b| i16::from_le_bytes([b[0], b[1]]) as f32 / 32768.0).collect();
    let mut t = Transcription::new(m, "ru", beam).unwrap_or_else(|e| fail(&e));
    t.push(&pcm);
    t.finish();
    let mut words = Vec::new();
    for piece in t.by_ref() {
        words.extend(piece);
    }
    words
}

fn main() {
    let a: Vec<String> = std::env::args().collect();
    if a.len() < 9 {
        fail("usage: tinyasr MODEL VAD PCM OUT THREADS BEAM PARENT KEEP");
    }
    let num = |i: usize| a[i].parse::<usize>().unwrap_or_else(|_| fail("bad number"));
    let (threads, beam, keep) = (num(5), num(6), num(8) == 1);
    let parent = format!("/proc/{}", a[7]);
    let started = Instant::now();
    let mut m = Models::load_file(&a[1], &a[2]).unwrap_or_else(|e| fail(e));
    m.set_threads(threads.max(1));
    let loaded = started.elapsed();
    if a[3] == "-" {
        for path in std::io::stdin().lines().map_while(Result::ok) {
            let raw = std::fs::read(&path).unwrap_or_else(|_| fail("cannot read"));
            let t = Instant::now();
            let words = decode(&m, &raw, beam);
            let text: Vec<String> = words.iter().map(|w| format!("{}@{:.2}", w.text, w.start)).collect();
            println!("{}\t{:.3}\t{}", path, t.elapsed().as_secs_f64(), text.join(" "));
        }
        return;
    }
    // The assistant is gone: nobody will read or delete the files.
    let orphan = || {
        let gone = !std::path::Path::new(&parent).exists();
        if gone {
            let base = a[4].strip_suffix(".out").unwrap_or(&a[4]);
            for path in [&a[3], &format!("{base}.pid"), &format!("{base}.err")] {
                let _ = std::fs::remove_file(path);
            }
        }
        gone
    };
    loop {
        let raw = loop {
            if let Ok(raw) = std::fs::read(&a[3]) {
                let _ = std::fs::remove_file(&a[3]);
                break raw;
            }
            if orphan() {
                return;
            }
            std::thread::sleep(Duration::from_millis(20));
        };
        let t = Instant::now();
        let words = decode(&m, &raw, beam);
        if orphan() {
            return;
        }
        let mut text = format!("# load {} decode {}\n", loaded.as_millis(), t.elapsed().as_millis());
        for w in &words {
            text.push_str(&format!("{:.2} {:.2} {}\n", w.start, w.end, w.text));
        }
        let part = format!("{}.part", a[4]);
        let done = std::fs::File::create(&part).and_then(|mut f| f.write_all(text.as_bytes()));
        if done.is_err() || std::fs::rename(&part, &a[4]).is_err() {
            fail("cannot write");
        }
        if !keep {
            return;
        }
    }
}
