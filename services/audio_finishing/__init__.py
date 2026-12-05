"""音の仕上げ (ブリーフ 030)

- turn_gaps: 発話の間を中身で決める (Windows でも使う。pydub だけ)
- loudness: ffmpeg の ebur128 で統合ラウドネス・True Peak を測る (Windows でも使う)
- fixed_mix: 声・BGM・ジングルを決めた利得で足す ffmpeg のフィルタ (Windows でも使う)
- plugin_host / voice_chain / mastering: iZotope を pedalboard で動かす (Mac だけ。
  pedalboard は関数の中で import するので、ここを import しても Windows で困らない)
"""
