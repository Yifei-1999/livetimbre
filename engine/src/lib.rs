//! Pitch and formant using Signalsmith Stretch (MIT).
//! The Python app loads the cdylib and keeps noise gate, EQ, and the cartoon edge.

use std::ffi::c_float;

mod stretch {
    #[repr(C)]
    pub struct Handle {
        _private: [u8; 0],
    }

    unsafe extern "C" {
        pub fn signalsmith_stretch_create(
            channel_count: i32,
            block_length: usize,
            interval: usize,
        ) -> *mut Handle;
        pub fn signalsmith_stretch_destroy(handle: *mut Handle);
        pub fn signalsmith_stretch_input_latency(handle: *mut Handle) -> usize;
        pub fn signalsmith_stretch_output_latency(handle: *mut Handle) -> usize;
        pub fn signalsmith_stretch_set_transpose_factor_semitones(
            handle: *mut Handle,
            semitones: f32,
            tonality_limit: f32,
        );
        pub fn signalsmith_stretch_set_formant_factor(
            handle: *mut Handle,
            multiplier: f32,
            compensate_pitch: i32,
        );
        pub fn signalsmith_stretch_process(
            handle: *mut Handle,
            input: *mut f32,
            input_length: usize,
            output: *mut f32,
            output_length: usize,
        );
    }
}

struct Stretch {
    inner: *mut stretch::Handle,
}

impl Stretch {
    fn low_latency(sample_rate: u32) -> Self {
        // About 40 ms of analysis, instead of the library's 120 ms default window.
        let block = ((sample_rate as f32) * 0.04).round() as usize;
        let interval = ((sample_rate as f32) * 0.01).round() as usize;
        let inner = unsafe { stretch::signalsmith_stretch_create(1, block.max(256), interval.max(64)) };
        assert!(!inner.is_null(), "Signalsmith Stretch did not start");
        Self { inner }
    }

    fn input_latency(&self) -> usize {
        unsafe { stretch::signalsmith_stretch_input_latency(self.inner) }
    }

    fn output_latency(&self) -> usize {
        unsafe { stretch::signalsmith_stretch_output_latency(self.inner) }
    }

    fn set_transpose_factor_semitones(&mut self, semitones: f32) {
        unsafe {
            stretch::signalsmith_stretch_set_transpose_factor_semitones(self.inner, semitones, 0.0);
        }
    }

    fn set_formant_factor(&mut self, multiplier: f32, compensate_pitch: bool) {
        unsafe {
            stretch::signalsmith_stretch_set_formant_factor(
                self.inner,
                multiplier,
                if compensate_pitch { 1 } else { 0 },
            );
        }
    }

    fn process(&mut self, input: &[f32], output: &mut [f32]) {
        unsafe {
            // The C wrapper takes a mutable pointer but only reads the input.
            // Different lengths are the time stretch: more input than output is faster speech.
            stretch::signalsmith_stretch_process(
                self.inner,
                input.as_ptr() as *mut f32,
                input.len(),
                output.as_mut_ptr(),
                output.len(),
            );
        }
    }
}

impl Drop for Stretch {
    fn drop(&mut self) {
        unsafe { stretch::signalsmith_stretch_destroy(self.inner) }
    }
}

pub struct Voice {
    sample_rate: u32,
    stretch: Stretch,
    semitones: f32,
    formant: f32,
}

impl Voice {
    pub fn new(sample_rate: u32) -> Self {
        let mut voice = Self {
            sample_rate,
            stretch: Stretch::low_latency(sample_rate),
            semitones: f32::NAN,
            formant: f32::NAN,
        };
        voice.apply(0.0, 1.0);
        voice
    }

    pub fn reset(&mut self) {
        *self = Self::new(self.sample_rate);
    }

    pub fn latency_frames(&self) -> usize {
        self.stretch.input_latency() + self.stretch.output_latency()
    }

    /// `formant` is a ratio. `1.0` keeps the original vocal-tract size while pitch moves.
    pub fn process(&mut self, input: &[f32], output: &mut [f32], semitones: f32, formant: f32) {
        let frames = input.len().min(output.len());
        self.process_stretch(&input[..frames], &mut output[..frames], semitones, formant);
    }

    /// `input` longer than `output` speaks faster. Pitch and formant stay on their own knobs.
    pub fn process_stretch(&mut self, input: &[f32], output: &mut [f32], semitones: f32, formant: f32) {
        self.apply(semitones, formant);
        self.stretch.process(input, output);
    }

    fn apply(&mut self, semitones: f32, formant: f32) {
        let formant = formant.clamp(0.5, 2.0);
        // The first call stores NaN, and NaN comparisons are never true.
        let pitch_changed = !self.semitones.is_finite() || (semitones - self.semitones).abs() > 0.05;
        let formant_changed = !self.formant.is_finite() || (formant - self.formant).abs() > 0.01;
        if pitch_changed {
            self.stretch.set_transpose_factor_semitones(semitones);
            self.semitones = semitones;
        }
        if pitch_changed || formant_changed {
            // Compensate so the formant knob is independent of the pitch knob.
            self.stretch.set_formant_factor(formant, true);
            self.formant = formant;
        }
    }
}

#[no_mangle]
pub extern "C" fn lt_create(sample_rate: u32) -> *mut Voice {
    Box::into_raw(Box::new(Voice::new(sample_rate)))
}

#[no_mangle]
pub unsafe extern "C" fn lt_destroy(voice: *mut Voice) {
    if !voice.is_null() {
        drop(Box::from_raw(voice));
    }
}

#[no_mangle]
pub unsafe extern "C" fn lt_reset(voice: *mut Voice) {
    if let Some(voice) = voice.as_mut() {
        voice.reset();
    }
}

#[no_mangle]
pub unsafe extern "C" fn lt_latency(voice: *const Voice) -> u32 {
    voice
        .as_ref()
        .map(|voice| voice.latency_frames() as u32)
        .unwrap_or(0)
}

#[no_mangle]
pub unsafe extern "C" fn lt_process(
    voice: *mut Voice,
    input: *const c_float,
    output: *mut c_float,
    frames: usize,
    semitones: c_float,
    formant: c_float,
) {
    lt_process_stretch(voice, input, frames, output, frames, semitones, formant);
}

#[no_mangle]
pub unsafe extern "C" fn lt_process_stretch(
    voice: *mut Voice,
    input: *const c_float,
    input_frames: usize,
    output: *mut c_float,
    output_frames: usize,
    semitones: c_float,
    formant: c_float,
) {
    let Some(voice) = voice.as_mut() else {
        return;
    };
    if input.is_null() || output.is_null() || input_frames == 0 || output_frames == 0 {
        return;
    }
    let input = std::slice::from_raw_parts(input, input_frames);
    let output = std::slice::from_raw_parts_mut(output, output_frames);
    voice.process_stretch(input, output, semitones, formant);
}

#[cfg(test)]
mod tests {
    use super::Voice;

    fn sine(freq: f32, seconds: f32, sample_rate: f32) -> Vec<f32> {
        let n = (seconds * sample_rate) as usize;
        (0..n)
            .map(|i| (2.0 * std::f32::consts::PI * freq * i as f32 / sample_rate).sin() * 0.4)
            .collect()
    }

    /// Several harmonics, so formant compensation does not drag a pure sine back down.
    fn stack(fundamental: f32, seconds: f32, sample_rate: f32) -> Vec<f32> {
        let n = (seconds * sample_rate) as usize;
        (0..n)
            .map(|i| {
                let t = i as f32 / sample_rate;
                (1..=4)
                    .map(|k| (2.0 * std::f32::consts::PI * fundamental * k as f32 * t).sin())
                    .sum::<f32>()
                    * 0.15
            })
            .collect()
    }

    fn tone_energy(samples: &[f32], freq: f32, sample_rate: f32) -> f32 {
        let w = 2.0 * std::f32::consts::PI * freq / sample_rate;
        let coeff = 2.0 * w.cos();
        let mut s1 = 0.0;
        let mut s2 = 0.0;
        for &sample in samples {
            let s0 = sample + coeff * s1 - s2;
            s2 = s1;
            s1 = s0;
        }
        s1 * s1 + s2 * s2 - coeff * s1 * s2
    }

    #[test]
    fn latency_stays_under_a_tenth_of_a_second() {
        let voice = Voice::new(48_000);
        let frames = voice.latency_frames();
        assert!(frames < 4_800, "algorithm latency is {frames} frames");
    }

    #[test]
    fn octave_up_moves_energy() {
        let sample_rate = 48_000.0;
        let mut voice = Voice::new(sample_rate as u32);
        let input = stack(220.0, 1.5, sample_rate);
        let mut output = vec![0.0; input.len()];
        voice.process(&input, &mut output, 12.0, 1.0);
        let skip = voice.latency_frames().saturating_add(sample_rate as usize / 5);
        let heard = &output[skip.min(output.len() - 1)..];
        let up = tone_energy(heard, 440.0, sample_rate);
        let stay = tone_energy(heard, 220.0, sample_rate);
        assert!(
            up > stay * 2.0,
            "expected energy near 440 Hz, up={up:.3} stay={stay:.3}"
        );
    }

    #[test]
    fn faster_speech_keeps_the_original_pitch() {
        let sample_rate = 48_000.0;
        let mut voice = Voice::new(sample_rate as u32);
        let input = stack(220.0, 1.5, sample_rate);
        let output_len = (input.len() as f32 / 1.25) as usize;
        let mut output = vec![0.0; output_len];
        voice.process_stretch(&input, &mut output, 0.0, 1.0);
        let skip = voice.latency_frames().saturating_add(sample_rate as usize / 5);
        let heard = &output[skip.min(output.len().saturating_sub(1))..];
        let stay = tone_energy(heard, 220.0, sample_rate);
        let sped = tone_energy(heard, 275.0, sample_rate);
        assert!(
            stay > sped,
            "speed changed the pitch, stay={stay:.3} sped={sped:.3}"
        );
    }

    #[test]
    fn identity_keeps_the_original_pitch() {
        let sample_rate = 48_000.0;
        let mut voice = Voice::new(sample_rate as u32);
        let input = sine(180.0, 1.2, sample_rate);
        let mut output = vec![0.0; input.len()];
        voice.process(&input, &mut output, 0.0, 1.0);
        let skip = voice.latency_frames().saturating_add(sample_rate as usize / 5);
        let heard = &output[skip.min(output.len() - 1)..];
        let kept = tone_energy(heard, 180.0, sample_rate);
        let moved = tone_energy(heard, 360.0, sample_rate);
        assert!(kept > moved, "identity moved the sine, kept={kept:.3} moved={moved:.3}");
    }
}
