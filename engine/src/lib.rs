//! Pitch and formant using Signalsmith Stretch (MIT).
//! Noise suppression uses RNNoise 0.1.1 (BSD), compiled into the same library.
//! The Python app loads the cdylib and keeps the noise gate, EQ, and the cartoon edge.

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
    fn new(sample_rate: u32, block_seconds: f32, interval_seconds: f32) -> Self {
        let block = ((sample_rate as f32) * block_seconds).round() as usize;
        let interval = ((sample_rate as f32) * interval_seconds).round() as usize;
        let inner = unsafe { stretch::signalsmith_stretch_create(1, block.max(256), interval.max(64)) };
        assert!(!inner.is_null(), "Signalsmith Stretch did not start");
        Self { inner }
    }

    fn low_latency(sample_rate: u32) -> Self {
        // About 40 ms of analysis, instead of the library's 120 ms default window.
        Self::new(sample_rate, 0.04, 0.01)
    }

    fn speech(sample_rate: u32) -> Self {
        // A little longer than the live window, still short of the 120 ms default.
        Self::new(sample_rate, 0.08, 0.02)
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
    speech: bool,
}

impl Voice {
    pub fn new(sample_rate: u32) -> Self {
        let mut voice = Self {
            sample_rate,
            stretch: Stretch::low_latency(sample_rate),
            semitones: f32::NAN,
            formant: f32::NAN,
            speech: false,
        };
        voice.apply(0.0, 1.0);
        voice
    }

    /// `speech` uses the longer analysis window. Live stays on the 40 ms window.
    pub fn set_profile(&mut self, speech: bool) {
        if speech == self.speech {
            return;
        }
        self.speech = speech;
        self.stretch = if speech {
            Stretch::speech(self.sample_rate)
        } else {
            Stretch::low_latency(self.sample_rate)
        };
        self.semitones = f32::NAN;
        self.formant = f32::NAN;
        self.apply(0.0, 1.0);
    }

    pub fn reset(&mut self) {
        let speech = self.speech;
        *self = Self::new(self.sample_rate);
        if speech {
            self.set_profile(true);
        }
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
pub unsafe extern "C" fn lt_set_profile(voice: *mut Voice, speech: u32) {
    if let Some(voice) = voice.as_mut() {
        voice.set_profile(speech != 0);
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

mod rnnoise {
    #[repr(C)]
    pub struct DenoiseState {
        _private: [u8; 0],
    }

    unsafe extern "C" {
        pub fn rnnoise_create(model: *mut u8) -> *mut DenoiseState;
        pub fn rnnoise_destroy(state: *mut DenoiseState);
        pub fn rnnoise_process_frame(state: *mut DenoiseState, output: *mut f32, input: *const f32) -> f32;
        pub fn rnnoise_get_frame_size() -> i32;
    }
}

pub struct Denoiser {
    inner: *mut rnnoise::DenoiseState,
}

impl Denoiser {
    pub fn new() -> Self {
        let inner = unsafe { rnnoise::rnnoise_create(std::ptr::null_mut()) };
        assert!(!inner.is_null(), "RNNoise did not start");
        Self { inner }
    }

    pub fn frame_size() -> usize {
        unsafe { rnnoise::rnnoise_get_frame_size() as usize }
    }

    /// One frame. Samples are in -1..1. The result lines up with the previous frame.
    pub fn process_frame(&mut self, input: &[f32], output: &mut [f32]) {
        let frame = Self::frame_size();
        assert!(frame <= 480 && input.len() >= frame && output.len() >= frame);
        let mut scaled = [0.0f32; 480];
        let mut raw = [0.0f32; 480];
        for index in 0..frame {
            scaled[index] = input[index] * 32768.0;
        }
        unsafe {
            rnnoise::rnnoise_process_frame(self.inner, raw.as_mut_ptr(), scaled.as_ptr());
        }
        for index in 0..frame {
            output[index] = raw[index] / 32768.0;
        }
    }
}

impl Drop for Denoiser {
    fn drop(&mut self) {
        unsafe { rnnoise::rnnoise_destroy(self.inner) }
    }
}

#[no_mangle]
pub extern "C" fn lt_denoise_create() -> *mut Denoiser {
    Box::into_raw(Box::new(Denoiser::new()))
}

#[no_mangle]
pub unsafe extern "C" fn lt_denoise_destroy(denoiser: *mut Denoiser) {
    if !denoiser.is_null() {
        drop(Box::from_raw(denoiser));
    }
}

#[no_mangle]
pub extern "C" fn lt_denoise_frame_size() -> u32 {
    Denoiser::frame_size() as u32
}

#[no_mangle]
pub unsafe extern "C" fn lt_denoise_process(
    denoiser: *mut Denoiser,
    input: *const c_float,
    output: *mut c_float,
    frames: usize,
) {
    let Some(denoiser) = denoiser.as_mut() else {
        return;
    };
    let frame = Denoiser::frame_size();
    if input.is_null() || output.is_null() || frame == 0 || frames < frame {
        return;
    }
    let input = std::slice::from_raw_parts(input, frames);
    let output = std::slice::from_raw_parts_mut(output, frames);
    // RNNoise accepts one frame at a time. Walk every whole frame so a longer
    // buffer is not left with an unprocessed tail. A leftover partial frame is
    // copied through, because it cannot be denoised on its own.
    let whole = frames - frames % frame;
    for (chunk_in, chunk_out) in input[..whole]
        .chunks_exact(frame)
        .zip(output[..whole].chunks_exact_mut(frame))
    {
        denoiser.process_frame(chunk_in, chunk_out);
    }
    if whole < frames {
        output[whole..].copy_from_slice(&input[whole..]);
    }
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
    fn speech_window_is_longer_and_reset_keeps_it() {
        let live = Voice::new(48_000);
        let mut speech = Voice::new(48_000);
        speech.set_profile(true);
        assert!(speech.latency_frames() > live.latency_frames());
        let frames = speech.latency_frames();
        speech.reset();
        assert_eq!(speech.latency_frames(), frames);
        speech.set_profile(false);
        assert_eq!(speech.latency_frames(), live.latency_frames());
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

    #[test]
    fn denoise_turns_noise_down_and_keeps_the_tone() {
        let mut denoiser = super::Denoiser::new();
        let frame = super::Denoiser::frame_size();
        let mut state = 0u64;
        let mut input = Vec::new();
        for index in 0..(frame * 80) {
            state = state.wrapping_mul(6364136223846793005).wrapping_add(1);
            let noise = ((state >> 33) as i32 as f32) / 2147483648.0;
            let tone = (2.0 * std::f32::consts::PI * 180.0 * index as f32 / 48_000.0).sin() * 0.25;
            input.push(tone + noise * 0.2);
        }
        let mut output = vec![0.0f32; input.len()];
        for (chunk_in, chunk_out) in input.chunks_exact(frame).zip(output.chunks_exact_mut(frame)) {
            denoiser.process_frame(chunk_in, chunk_out);
        }
        let skip = frame * 4;
        let noisy = roughness(&input[skip..]);
        let cleaned = roughness(&output[skip..]);
        let kept = tone_energy(&output[skip..], 180.0, 48_000.0);
        let moved = tone_energy(&output[skip..], 360.0, 48_000.0);
        assert!(cleaned < noisy * 0.55, "noise stayed, cleaned={cleaned:.3} noisy={noisy:.3}");
        assert!(kept > moved, "the tone moved, kept={kept:.3} moved={moved:.3}");
    }

    #[test]
    fn denoise_process_covers_every_frame() {
        let frame = super::Denoiser::frame_size();
        let tail = 17;
        let frames = frame * 2 + tail;
        let mut state = 0u64;
        let mut input = Vec::with_capacity(frames);
        for index in 0..frames {
            state = state.wrapping_mul(6364136223846793005).wrapping_add(1);
            let noise = ((state >> 33) as i32 as f32) / 2147483648.0;
            let tone = (2.0 * std::f32::consts::PI * 180.0 * index as f32 / 48_000.0).sin() * 0.25;
            input.push(tone + noise * 0.2);
        }

        let mut sequential = super::Denoiser::new();
        let mut expected = vec![0.0f32; frames];
        for (chunk_in, chunk_out) in input[..frame * 2]
            .chunks_exact(frame)
            .zip(expected[..frame * 2].chunks_exact_mut(frame))
        {
            sequential.process_frame(chunk_in, chunk_out);
        }
        expected[frame * 2..].copy_from_slice(&input[frame * 2..]);

        let mut batched = super::Denoiser::new();
        let mut output = vec![42.0f32; frames];
        unsafe {
            super::lt_denoise_process(&mut batched, input.as_ptr(), output.as_mut_ptr(), frames);
        }
        assert_eq!(output, expected);
    }

    fn roughness(samples: &[f32]) -> f32 {
        samples.windows(2).map(|pair| {
            let delta = pair[1] - pair[0];
            delta * delta
        }).sum()
    }
}
