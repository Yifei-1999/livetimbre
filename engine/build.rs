fn main() {
    println!("cargo:rerun-if-changed=third_party/wrapper.cpp");
    println!("cargo:rerun-if-changed=third_party/wrapper.h");
    cc::Build::new()
        .cpp(true)
        .std("c++14")
        .file("third_party/wrapper.cpp")
        .include("third_party")
        .include("third_party/signalsmith-stretch")
        .compile("signalsmith-stretch");

    // RNNoise 0.1.1, BSD. The weight tables are the ones shipped in that tag.
    let rnnoise = [
        "third_party/rnnoise/src/denoise.c",
        "third_party/rnnoise/src/rnn.c",
        "third_party/rnnoise/src/rnn_data.c",
        "third_party/rnnoise/src/pitch.c",
        "third_party/rnnoise/src/kiss_fft.c",
        "third_party/rnnoise/src/celt_lpc.c",
    ];
    for file in rnnoise {
        println!("cargo:rerun-if-changed={file}");
    }
    let mut build = cc::Build::new();
    build
        .include("third_party/rnnoise/include")
        .include("third_party/rnnoise/src")
        .define("_USE_MATH_DEFINES", None)
        .define("M_PI", "3.14159265358979323846");
    if std::env::var("CARGO_CFG_TARGET_ENV").as_deref() == Ok("msvc") {
        build.flag("/std:c11");
    } else {
        build.flag("-std=c11");
    }
    for file in rnnoise {
        build.file(file);
    }
    build.compile("rnnoise");
}
