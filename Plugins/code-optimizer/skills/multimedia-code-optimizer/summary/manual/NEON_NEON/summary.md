# 通道的前后换位可用vextq_s16替换vcombine_s16

例如：const int16x8_t E1 = vcombine_s16(vget_high_s16(E_tmp), vget_low_s16(E_tmp));
可替换为：vextq_s16(E_temp, E_temp, 4);
将取高低位组合的逻辑变为直接拼接截，可减少指令数，并提升性能
